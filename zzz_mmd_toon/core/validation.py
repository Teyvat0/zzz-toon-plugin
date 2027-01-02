# SPDX-License-Identifier: GPL-3.0-or-later
"""可复现的数据无损守卫校验（覆盖骨架、网格、UV、权重、形态键与着色图）。"""
import hashlib
import json
import math
import struct
from pathlib import Path
try:
    import numpy as np
except ImportError:
    np = None

from .constants import EYE_SLEEP_EPSILON, LIGHT_VEIL_NODE, MESH_GUARD_SCHEMA, PAUSED_EYE_PROP
from .hashing import artifact, digest, file_hash
from .queries import (
    current_face_light,
    current_light,
    eye_shadow_tint_input,
    gn_mod_get_input,
    gn_mod_has_input,
    head_bone,
    scene_compositor_tree,
    surface_blend_mode,
)

_EMPTY_WEIGHTS_TOKEN = struct.pack('<Q', 2) + b'[]'
_NORMALS_POLY_DT = np.dtype([('ls', '<i4'), ('lt', '<i4'), ('sm', np.bool_)], align=False) if np is not None else None
_MESH_TRI_DT = np.dtype([('v', '<3i4'), ('m', '<i4')], align=False) if np is not None else None


def skeleton(arm):
    """Native build may alter constraints/use_connect, never rest or hierarchy."""
    return digest([{'name': b.name, 'jp': getattr(getattr(arm.pose.bones[b.name], 'mmd_bone', None), 'name_j', ''),
                    'parent': b.parent.name if b.parent else None, 'head': list(b.head_local),
                    'tail': list(b.tail_local), 'rest': [list(row) for row in b.matrix_local], 'deform': b.use_deform}
                   for b in arm.data.bones])


# Incompatible with v2: rebuild from trusted PMX/checkpoint, NEVER rebase old runs.
# MESH_GUARD_SCHEMA imported from .constants

_INTRINSIC_MESH_ATTRIBUTES = {
    'position': ('FLOAT_VECTOR', 'POINT'), '.edge_verts': ('INT32_2D', 'EDGE'),
    '.corner_vert': ('INT', 'CORNER'), '.corner_edge': ('INT', 'CORNER'),
    'material_index': ('INT', 'FACE'),
}  # These exact serialized values are protected separately below.
_MESH_SELECTION_ATTRIBUTES = {
    '.select_vert': ('BOOLEAN', 'POINT'), '.select_edge': ('BOOLEAN', 'EDGE'),
    '.select_poly': ('BOOLEAN', 'FACE'), '.hide_vert': ('BOOLEAN', 'POINT'),
    '.hide_edge': ('BOOLEAN', 'EDGE'), '.hide_poly': ('BOOLEAN', 'FACE'),
}  # Mesh/UV editor selection and hide UI, not shader/object hide_render.
# Every generic Mesh attribute type exposed by Blender 4.4+/5.x RNA.
# Unknown types/domains fail closed instead of falling back to repr/rounded JSON.
_ATTRIBUTE_STORAGE = {
    'FLOAT': ('value', '<f'), 'INT': ('value', '<i'),
    'FLOAT_VECTOR': ('vector', '<3f'), 'FLOAT_COLOR': ('color', '<4f'),
    'BYTE_COLOR': ('color_srgb', '<4B'), 'STRING': ('value', None),
    'BOOLEAN': ('value', '<?'), 'FLOAT2': ('vector', '<2f'),
    'INT8': ('value', '<b'), 'INT16_2D': ('value', '<2h'),
    'INT32_2D': ('value', '<2i'), 'QUATERNION': ('value', '<4f'),
    'FLOAT4X4': ('value', '<16f'),
}


def _mesh_token(stream, value):
    """Unambiguous UTF-8 metadata boundary; binary payloads have explicit lengths."""
    payload = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    stream.update(struct.pack('<Q', len(payload)))
    stream.update(payload)


def _stable_attributes(mesh):
    # Exact UI-only exclusions, not a general dot/ZZZ prefix escape hatch. UV
    # selection/hide is transient; UV pins (.pn.<name>), crease/custom data stay.
    uv_selection = {prefix + uv.name: ('BOOLEAN', 'CORNER')
                    for uv in mesh.uv_layers for prefix in ('.vs.', '.es.')}
    excluded = {**_INTRINSIC_MESH_ATTRIBUTES, **_MESH_SELECTION_ATTRIBUTES, **uv_selection}
    attributes = []
    for attribute in mesh.attributes:
        expected = excluded.get(attribute.name)
        if expected is not None:
            if (attribute.data_type, attribute.domain) != expected:
                raise RuntimeError('Invalid intrinsic/UI attribute layout: ' + repr((attribute.name, attribute.data_type, attribute.domain, expected)))
            continue
        attributes.append(attribute)
    return sorted(attributes, key=lambda attribute: attribute.name)


def authored_attributes(mesh):
    """All stable non-intrinsic POINT/EDGE/FACE/CORNER author layers, bit-exact.

    Protect membership/name/domain/type/count and every value, including normals,
    UV FLOAT2 layers, UV pins, colors, creases and unknown/custom-named layers.
    Exclude only separately-hashed intrinsic data and exact transient selection
    layers. Attribute editor active selection is UI, not author structure; color
    default/render identity is structural and is protected by uv_structure.
    """
    h = hashlib.sha256()
    counts = {'POINT': len(mesh.vertices), 'EDGE': len(mesh.edges),
              'FACE': len(mesh.polygons), 'CORNER': len(mesh.loops)}
    attributes = _stable_attributes(mesh)
    _mesh_token(h, ('authored-attributes.v1', len(attributes)))
    for attribute in attributes:
        name, data_type, domain = attribute.name, attribute.data_type, attribute.domain
        if domain not in counts or data_type not in _ATTRIBUTE_STORAGE:
            raise RuntimeError('Unsupported stable authored attribute: ' + repr((name, data_type, domain)))
        if len(attribute.data) != counts[domain]:
            raise RuntimeError('Invalid stable authored attribute length: ' + repr((name, domain, len(attribute.data), counts[domain])))
        _mesh_token(h, (name, data_type, domain, len(attribute.data)))
        field, fmt = _ATTRIBUTE_STORAGE[data_type]
        n_items = len(attribute.data)
        if np is not None and hasattr(attribute.data, 'foreach_get') and n_items and data_type not in {'STRING', 'FLOAT4X4'}:
            if data_type == 'BYTE_COLOR':
                buf = np.empty(n_items * 4, dtype=np.float32)
                attribute.data.foreach_get(field, buf)
                scaled = np.rint(buf.astype(np.float64) * 255.0)
                if not np.isfinite(scaled).all() or scaled.min() < 0 or scaled.max() > 255:
                    raise RuntimeError('Invalid BYTE_COLOR value in authored attribute: ' + repr(name))
                h.update(scaled.astype(np.uint8).tobytes())
                continue
            if data_type == 'INT8':
                buf = np.empty(n_items, dtype=np.int32)
                attribute.data.foreach_get(field, buf)
                if buf.min() < -128 or buf.max() > 127:
                    raise RuntimeError('Invalid INT8 value in authored attribute: ' + repr(name))
                h.update(buf.astype('<i1').tobytes())
                continue
            if data_type == 'INT16_2D':
                buf = np.empty(n_items * 2, dtype=np.int32)
                attribute.data.foreach_get(field, buf)
                if buf.min() < -32768 or buf.max() > 32767:
                    raise RuntimeError('Invalid INT16_2D value in authored attribute: ' + repr(name))
                h.update(buf.astype('<i2').tobytes())
                continue
            fast_dt = {
                'FLOAT': ('<f4', 1), 'INT': ('<i4', 1),
                'FLOAT_VECTOR': ('<f4', 3), 'FLOAT_COLOR': ('<f4', 4),
                'BOOLEAN': (np.bool_, 1), 'FLOAT2': ('<f4', 2),
                'INT32_2D': ('<i4', 2), 'QUATERNION': ('<f4', 4),
            }.get(data_type)
            if fast_dt is not None:
                dt, stride = fast_dt
                buf = np.empty(n_items * stride, dtype=dt)
                attribute.data.foreach_get(field, buf)
                h.update(buf.tobytes())
                continue
        for item in attribute.data:
            value = getattr(item, field)
            if data_type == 'STRING':
                # RNA returns raw bytes, not necessarily valid UTF-8 author text.
                payload = value.encode('utf-8') if isinstance(value, str) else bytes(value)
                h.update(struct.pack('<Q', len(payload)))
                h.update(payload)
            elif data_type == 'BYTE_COLOR':
                # color_srgb exposes the original uchar4 / 255 (unlike the decoded
                # linear `color`). Rounding recovers exact original bytes, with no
                # epsilon/quantization tolerance between distinct stored values.
                h.update(struct.pack(fmt, *(round(float(channel) * 255) for channel in value)))
            elif data_type == 'FLOAT4X4':
                h.update(struct.pack(fmt, *(component for row in value for component in row)))
            elif isinstance(value, (bool, int, float)):
                h.update(struct.pack(fmt, value))
            else:
                h.update(struct.pack(fmt, *value))
    return h.hexdigest()


def shape_structure(mesh):
    """Shape topology, not animated/evaluated state; coords are hashed separately.

    Intentionally exclude value/eval_time. Also exclude slider_min/slider_max and
    mute: native MMD Tools core/vmd/importer.py:509-510 expands bounds for VMD,
    core/morph.py:423-431 expands bounds/unmutes keys during cleanup, and
    core/sdef.py:62 toggles the SDEF key mute. Freezing these breaks native use.
    Active key/show-only edit UI and action/driver evaluation are not frozen.
    """
    keys = mesh.shape_keys
    if keys is None:
        return None
    blocks = list(keys.key_blocks)

    def reference(key):
        if key is None:
            return None
        for index, candidate in enumerate(blocks):
            if key == candidate:
                return (index, candidate.name)
        raise RuntimeError('ShapeKey references a key outside its authored Key datablock')

    return {'use_relative': bool(keys.use_relative), 'reference_key': reference(keys.reference_key),
            'keys': [(key.name, reference(key.relative_key), key.vertex_group, float(key.frame),
                      key.interpolation, bool(key.lock_shape), len(key.data)) for key in blocks]}


def uv_structure(mesh):
    """Ordered UV identities + active/render/clone, and default/render color names.

    No accesses to UV vertex/edge-selection or pin collections: those RNA getters
    may create storage. Existing pins are protected by authored_attributes without
    materializing any cache or changing absent/present layer state.
    """
    colors = mesh.color_attributes
    return {'layers': [(uv.name, bool(uv.active), bool(uv.active_render), bool(uv.active_clone), len(uv.data))
                       for uv in mesh.uv_layers],
            'active_index': int(mesh.uv_layers.active_index),
            'active_name': mesh.uv_layers.active.name if mesh.uv_layers.active else None,
            'default_color_name': colors.default_color_name,
            'render_color_index': int(colors.render_color_index)}


def normal_inputs(mesh):
    """Bit-exact serialized inputs, NOT runtime calculated corner-normal cache.

    Blender 4.4 stores custom normals as CORNER INT16_2D. Calculated float3
    corner_normals is non-injective and a runtime cache; cancelling normal fans
    can yield different decoded values without an author-data edit. Protect the
    actual signed-short2, both sharp masks, edge/corner topology and smoothing.
    Positions are separately included by mesh_state. Never mutate/update normals.
    """
    h = hashlib.sha256()
    n_edges, n_loops, n_polys = len(mesh.edges), len(mesh.loops), len(mesh.polygons)
    h.update(json.dumps(('normal-inputs.v1', len(mesh.vertices), n_edges,
                         n_loops, n_polys), separators=(',', ':')).encode('ascii'))
    if np is not None and hasattr(mesh.edges, 'foreach_get'):
        if n_edges:
            ev = np.empty(n_edges * 2, dtype='<i4')
            mesh.edges.foreach_get('vertices', ev)
            h.update(ev.tobytes())
        if n_loops:
            lv = np.empty(n_loops, dtype='<i4')
            le = np.empty(n_loops, dtype='<i4')
            mesh.loops.foreach_get('vertex_index', lv)
            mesh.loops.foreach_get('edge_index', le)
            lp = np.empty((n_loops, 2), dtype='<i4')
            lp[:, 0] = lv
            lp[:, 1] = le
            h.update(lp.tobytes())
        if n_polys:
            ls = np.empty(n_polys, dtype='<i4')
            lt = np.empty(n_polys, dtype='<i4')
            sm = np.empty(n_polys, dtype=np.bool_)
            mesh.polygons.foreach_get('loop_start', ls)
            mesh.polygons.foreach_get('loop_total', lt)
            mesh.polygons.foreach_get('use_smooth', sm)
            pa = np.empty(n_polys, dtype=_NORMALS_POLY_DT)
            pa['ls'] = ls
            pa['lt'] = lt
            pa['sm'] = sm
            h.update(pa.tobytes())
    else:
        for edge in mesh.edges:
            h.update(struct.pack('<2i', *edge.vertices))
        for loop in mesh.loops:
            h.update(struct.pack('<2i', loop.vertex_index, loop.edge_index))
        for polygon in mesh.polygons:
            h.update(struct.pack('<2i?', polygon.loop_start, polygon.loop_total, polygon.use_smooth))
    for name, data_type, domain in (('custom_normal', 'INT16_2D', 'CORNER'),
                                    ('sharp_edge', 'BOOLEAN', 'EDGE'),
                                    ('sharp_face', 'BOOLEAN', 'FACE')):
        attribute = mesh.attributes.get(name)
        metadata = None if attribute is None else (attribute.data_type, attribute.domain, len(attribute.data))
        h.update(json.dumps((name, metadata), separators=(',', ':')).encode('utf-8'))
        if attribute is None:
            continue
        if attribute.data_type != data_type or attribute.domain != domain:
            raise RuntimeError('Unsupported authored normal attribute: ' + repr((name, metadata)))
        n_attr = len(attribute.data)
        if np is not None and hasattr(attribute.data, 'foreach_get') and n_attr:
            if data_type == 'INT16_2D':
                buf = np.empty(n_attr * 2, dtype=np.int32)
                attribute.data.foreach_get('value', buf)
                if buf.min() < -32768 or buf.max() > 32767:
                    raise RuntimeError('Invalid INT16_2D normal value: ' + repr(name))
                h.update(buf.astype('<i2').tobytes())
            else:
                buf = np.empty(n_attr, dtype=np.bool_)
                attribute.data.foreach_get('value', buf)
                h.update(buf.tobytes())
        elif data_type == 'INT16_2D':
            for item in attribute.data:
                h.update(struct.pack('<2h', *item.value))
        else:
            for item in attribute.data:
                h.update(struct.pack('<?', item.value))
    return h.hexdigest()


def mesh_state(parts):
    """Strict v3 author store; no normal-cache reads, repairs or baseline writes."""
    rows = []
    for slot, ob in sorted(parts.items()):
        mesh = ob.data
        h = hashlib.sha256()
        n_v, n_e, n_l, n_p = len(mesh.vertices), len(mesh.edges), len(mesh.loops), len(mesh.polygons)
        _mesh_token(h, ('mesh-part.v3', n_v, n_e, n_l, n_p))
        # Keep all groups including unused/zero weights and lock flags. Evaluated
        # GN outline does not author groups; no name-based renderer escape hatch.
        group_names = [group.name for group in ob.vertex_groups]
        _mesh_token(h, [(group.name, bool(group.lock_weight)) for group in ob.vertex_groups])
        weight_cache = {}
        if np is not None and hasattr(mesh.vertices, 'foreach_get'):
            if n_v:
                co = np.empty(n_v * 3, dtype='<f4')
                mesh.vertices.foreach_get('co', co)
                co_mv = memoryview(co.tobytes())
                for vi, v in enumerate(mesh.vertices):
                    h.update(co_mv[vi * 12 : (vi + 1) * 12])
                    v_groups = v.groups
                    if len(v_groups):
                        weights = tuple(sorted((group_names[g.group], float(g.weight)) for g in v_groups))
                        tok = weight_cache.get(weights)
                        if tok is None:
                            payload = json.dumps(weights, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
                            tok = struct.pack('<Q', len(payload)) + payload
                            if len(weight_cache) < 8192:
                                weight_cache[weights] = tok
                        h.update(tok)
                    else:
                        h.update(_EMPTY_WEIGHTS_TOKEN)
            if n_p:
                ls = np.empty(n_p, dtype='<i4')
                lt = np.empty(n_p, dtype='<i4')
                mi = np.empty(n_p, dtype='<i4')
                lv = np.empty(n_l, dtype='<i4')
                mesh.polygons.foreach_get('loop_start', ls)
                mesh.polygons.foreach_get('loop_total', lt)
                mesh.polygons.foreach_get('material_index', mi)
                if n_l:
                    mesh.loops.foreach_get('vertex_index', lv)
                if int(lt.min()) == 3 and int(lt.max()) == 3 and n_l == n_p * 3 and np.array_equal(ls, np.arange(0, n_l, 3, dtype='<i4')):
                    tris = np.empty(n_p, dtype=_MESH_TRI_DT)
                    tris['v'] = lv.reshape(n_p, 3)
                    tris['m'] = mi
                    h.update(tris.tobytes())
                else:
                    lv_mv = memoryview(lv.tobytes())
                    mi_mv = memoryview(mi.tobytes())
                    for pi in range(n_p):
                        s = int(ls[pi]) * 4
                        t = int(lt[pi]) * 4
                        h.update(lv_mv[s : s + t])
                        h.update(mi_mv[pi * 4 : (pi + 1) * 4])
        else:
            for v in mesh.vertices:
                h.update(struct.pack('<3f', *v.co))
                weights = sorted((group_names[g.group], float(g.weight)) for g in v.groups)
                _mesh_token(h, weights)
            for p in mesh.polygons:
                h.update(struct.pack('<%di' % len(p.vertices), *p.vertices))
                h.update(struct.pack('<i', p.material_index))
        h.update(normal_inputs(mesh).encode('ascii'))
        h.update(authored_attributes(mesh).encode('ascii'))
        _mesh_token(h, uv_structure(mesh))
        _mesh_token(h, shape_structure(mesh))
        if mesh.shape_keys:
            if np is not None and n_v and hasattr(mesh.vertices, 'foreach_get'):
                kb_buf = np.empty(n_v * 3, dtype='<f4')
                for key in mesh.shape_keys.key_blocks:
                    if len(key.data) == n_v and hasattr(key.data, 'foreach_get'):
                        key.data.foreach_get('co', kb_buf)
                        h.update(kb_buf.tobytes())
                    else:
                        for v in key.data:
                            h.update(struct.pack('<3f', *v.co))
            else:
                for key in mesh.shape_keys.key_blocks:
                    for v in key.data:
                        h.update(struct.pack('<3f', *v.co))
        rows.append((slot, h.hexdigest(), bool(mesh.has_custom_normals)))
    return digest({'schema': MESH_GUARD_SCHEMA, 'parts': rows})


def semantic_slots(meshes, material_slot):
    """Retired decoded-normal/rounded legacy split; deliberately fail closed.

    Only legacy mmd_adapter.prepare called this helper; prepare_universal uses
    native_split.separate's exact serialized POINT/EDGE/CORNER/FACE provenance.
    Do not silently substitute a different equivalence signature or revive old
    baselines. In particular this function must never read computed normals.
    """
    raise RuntimeError('旧版近似拆分验证已停用；请使用 native_split.separate 的 serialized provenance，并从可信原PMX重新配置')


def socket_key(socket):
    """A repeated label (Math 'Value') is not a socket identity."""
    node = socket.node
    collection = node.outputs if socket.is_output else node.inputs
    return (socket.identifier, list(collection).index(socket), socket.name)


def link_key(link):
    return (link.from_node.name, socket_key(link.from_socket),
            link.to_node.name, socket_key(link.to_socket))


def _socket_index_map(tree):
    idxs = {}
    for node in tree.nodes:
        for i, s in enumerate(node.inputs):
            idxs[s.as_pointer() if hasattr(s, 'as_pointer') else id(s)] = (s.identifier, i, s.name)
        for i, s in enumerate(node.outputs):
            idxs[s.as_pointer() if hasattr(s, 'as_pointer') else id(s)] = (s.identifier, i, s.name)
    return idxs


def _fast_socket_key(socket, idxs):
    k = socket.as_pointer() if hasattr(socket, 'as_pointer') else id(socket)
    res = idxs.get(k)
    return res if res is not None else socket_key(socket)


def editable_inputs_spec(tree):
    """解析受控实时热调输入白名单声明；声明异常则阻断。"""
    raw = tree.get('zzz_editable_inputs') if hasattr(tree, 'get') else None
    if not raw:
        return {}
    if not isinstance(raw, str):
        raise RuntimeError('白名单属性 zzz_editable_inputs 必须是 JSON 字符串')
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise RuntimeError('白名单属性 zzz_editable_inputs 解析失败') from exc
    if not isinstance(parsed, dict):
        raise RuntimeError('白名单属性 zzz_editable_inputs 必须是字典')
    return parsed


def editable_image_nodes_spec(tree):
    """解析允许替换图像的可编辑图像节点白名单（如 ZZZ_ExternalLUT）。"""
    raw = tree.get('zzz_editable_image_nodes') if hasattr(tree, 'get') else None
    if not raw:
        return set()
    if not isinstance(raw, str):
        raise RuntimeError('白名单属性 zzz_editable_image_nodes 必须是 JSON 字符串')
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise RuntimeError('白名单属性 zzz_editable_image_nodes 解析失败') from exc
    if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
        raise RuntimeError('白名单属性 zzz_editable_image_nodes 必须是字符串列表')
    return set(parsed)


def _validate_editable_value(name, spec, value):
    """校验实时热调参数类型、有限性与安全范围。"""
    if not isinstance(spec, dict):
        raise RuntimeError('非法白名单条目规格: ' + str(name))
    kind = spec.get('type')
    lo = float(spec.get('min', -math.inf))
    hi = float(spec.get('max', math.inf))
    if kind in ('FLOAT', 'INT'):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuntimeError(f'白名单热调参数类型无效: {name}={value}')
        if not (lo <= value <= hi) or not math.isfinite(value):
            raise RuntimeError(f'白名单热调参数超出安全范围: {name}={value}')
        if kind == 'INT' and value != int(value):
            raise RuntimeError(f'白名单热调参数超出安全范围: {name}={value}')
        return
    if kind == 'BOOL' and isinstance(value, bool):
        return
    if kind in ('RGBA', 'VECTOR'):
        try:
            vals = [float(x) for x in value]
        except TypeError as exc:
            raise RuntimeError(f'白名单热调颜色无效: {name}') from exc
        if len(vals) != (4 if kind == 'RGBA' else 3) or not all(math.isfinite(x) and lo <= x <= hi for x in vals):
            raise RuntimeError(f'白名单热调颜色超出安全范围: {name}={vals}')
        return
    raise RuntimeError(f'不支持的白名单热调参数类型: {name} ({kind})')


def graph_state(tree, seen=None, *, _contents=None, _normalize_scene=True):
    seen = set() if seen is None else seen
    cache = {} if _contents is None else _contents
    key = tree.as_pointer()
    if key in seen:
        return {'shared': tree.name}
    seen.add(key)
    if key not in cache:
        cache[key] = _graph_contents(tree, normalize_scene=_normalize_scene)
    state, children = cache[key]
    # Sharing markers depend on traversal from this root. Only the local RNA
    # reads are cached, so the serialized contract remains identical.
    nodes = [dict(row, tree=graph_state(children[row['name']], seen, _contents=cache, _normalize_scene=_normalize_scene))
             if row['name'] in children else row for row in state['nodes']]
    return dict(state, nodes=nodes)


def _graph_contents(tree, *, normalize_scene=True):
    nodes, children = [], {}
    sidxs = _socket_index_map(tree)
    is_light_head = (
        tree.get('zzz_role') == 'light_head'
        or (
            getattr(tree, 'bl_idname', '') == 'GeometryNodeTree'
            and tree.get('zzz_owner') is not None
            and tree.name.split('.')[0] == 'ZZZ_LightHead'
        )
    )
    # Driven values are evaluated inputs, not authored defaults. Protect the
    # driver contract itself, allowing Sun color/energy to evaluate normally.
    curves = list(tree.animation_data.drivers) if tree.animation_data else []
    driven = {f.data_path for f in curves}
    def _target_id(target):
        if is_light_head and target.data_path in {'color.r', 'color.g', 'color.b', 'energy'} and target.id is not None:
            return '<live_main_light>'
        if (normalize_scene and getattr(target, 'id_type', '') == 'SCENE'
                and str(getattr(target, 'data_path', '')).startswith('zzz_toon.') and target.id is not None):
            return '<live_scene>'
        return target.id.name if target.id else None
    driver_state = [(f.data_path, f.array_index, f.driver.type, f.driver.expression,
                     [(v.name, v.type, [(_target_id(t), t.data_path) for t in v.targets])
                      for v in f.driver.variables]) for f in curves]
    interface = []
    if hasattr(tree, 'interface'):
        interface = [(s.identifier, s.name, s.in_out, s.socket_type)
                     for s in tree.interface.items_tree if s.item_type == 'SOCKET']
    editable_img_nodes = editable_image_nodes_spec(tree)
    for node in sorted(tree.nodes, key=lambda n: n.name):
        node_editable = editable_inputs_spec(node.node_tree) if (getattr(node, 'type', None) == 'GROUP' and getattr(node, 'node_tree', None) is not None) else {}
        defaults = []
        for socket in node.inputs:
            if hasattr(socket, 'default_value'):
                if socket.path_from_id('default_value') in driven:
                    defaults.append((socket_key(socket), {'driven': True}))
                    continue
                if not getattr(socket, 'is_linked', False) and socket.name in node_editable:
                    _validate_editable_value(socket.name, node_editable[socket.name], socket.default_value)
                    defaults.append((_fast_socket_key(socket, sidxs), {'live_editable': socket.name}))
                    continue
                v = socket.default_value
                if isinstance(v, (str, bool, int, float)):
                    val = v
                elif hasattr(v, 'name'):
                    if (
                        is_light_head
                        and getattr(socket, 'type', '') == 'OBJECT'
                        and getattr(v, 'type', None) == 'LIGHT'
                        and getattr(getattr(v, 'data', None), 'type', None) == 'SUN'
                    ):
                        val = {'live_main_light': True}
                    else:
                        val = {'id': v.name}
                else:
                    try:
                        val = list(v)
                    except TypeError:
                        val = str(v)
                defaults.append((_fast_socket_key(socket, sidxs), val))
        row = {'name': node.name, 'type': node.bl_idname, 'defaults': defaults}
        for prop in ('operation', 'blend_type', 'aov_name', 'attribute_name', 'attribute_type', 'uv_map',
                     'layer', 'interpolation', 'extension', 'projection', 'data_type', 'use_clamp',
                     'mute', 'is_active_output', 'domain', 'transform_space', 'input_type',
                     'convert_from', 'convert_to', 'vector_type', 'clamp_type', 'reference_dimension'):
            if hasattr(node, prop):
                row[prop] = getattr(node, prop)
        if node.name in editable_img_nodes:
            im = getattr(node, 'image', None)
            if im is not None:
                if im.colorspace_settings.name != 'Non-Color' or tuple(im.size) != (1024, 32) or not (im.packed_file or im.source == 'GENERATED'):
                    raise RuntimeError('白名单图像节点格式/色彩空间/打包校验失败: ' + node.name)
            row['image'] = {'live_editable_image': node.name}
        elif getattr(node, 'image', None):
            import bpy
            raw_fp = getattr(node.image, 'filepath', '') or ''
            image_path = str(Path(bpy.path.abspath(raw_fp, library=node.image.library)).resolve()) if raw_fp else ('GENERATED:' + node.image.name)
            row['image'] = [image_path, node.image.colorspace_settings.name, node.image.alpha_mode]
        if getattr(node, 'node_tree', None):
            children[row['name']] = node.node_tree
        if node.type in {'RGB', 'VALUE'}:
            row['outputs'] = [
                (
                    socket.name,
                    {'driven': True} if socket.path_from_id('default_value') in driven
                    else (list(socket.default_value) if hasattr(socket.default_value, '__len__') else socket.default_value),
                )
                for socket in node.outputs if hasattr(socket, 'default_value')
            ]
        if node.type=='VALTORGB':
            row['ramp']={'interpolation':node.color_ramp.interpolation,'elements':[(float(e.position),list(e.color)) for e in node.color_ramp.elements]}
        nodes.append(row)
    return {'identity': tree.name, 'interface': interface,
            'editable_inputs': tree.get('zzz_editable_inputs') if hasattr(tree, 'get') else None,
            'editable_image_nodes': tree.get('zzz_editable_image_nodes') if hasattr(tree, 'get') else None,
            'nodes': nodes,
            'drivers': sorted(driver_state, key=lambda item: (item[0], item[1])),
            'links': sorted((link.from_node.name, _fast_socket_key(link.from_socket, sidxs),
                             link.to_node.name, _fast_socket_key(link.to_socket, sidxs)) for link in tree.links)}, children


def material_targets(root):
    """Stable native material-Morph targets, not animatable offset values."""
    return [(m.name, [(d.material_data.name if d.material_data else None,
                       int(d.material_id),
                       d.related_mesh_data.name if d.related_mesh_data else None)
                      for d in m.data]) for m in root.mmd_root.material_morphs]


def _graph_cached(tree, cache, contents, *, normalize_scene=True):
    """同一棵树在一次校验里只摘要一次（P2），结果与逐次调用 graph_state 完全一致。"""
    if tree is None:
        return None
    key = tree.as_pointer()
    hit = cache.get(key)
    if hit is None:
        hit = graph_state(tree, _contents=contents, _normalize_scene=normalize_scene)
        cache[key] = hit
    return hit


def _managed_light_veil(mat):
    """严格白名单识别插件受管的 ZZZ_LightVeil 节点；任一条件不符则 fail-closed 返回 None。"""
    if mat.get('preview_role') != 'hair':
        return None
    tree = getattr(mat, 'node_tree', None)
    if tree is None:
        return None
    veil = tree.nodes.get(LIGHT_VEIL_NODE)
    if veil is None:
        return None
    if getattr(veil, 'type', None) != 'GROUP':
        return None
    ng = getattr(veil, 'node_tree', None)
    if ng is None:
        return None
    if (ng.get('zzz_toon_role') != 'ZZZ_LightVeil'
            or ng.get('zzz_owner') != mat.get('zzz_owner')
            or str(ng.get('zzz_version')) != '2'):
        return None
    strength = veil.inputs.get('Strength')
    if strength is None or getattr(strength, 'is_linked', False):
        return None
    try:
        sv = float(strength.default_value)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(sv) and 0.0 <= sv <= 1.0):
        return None
    sh_in = veil.inputs.get('Shader')
    sh_out = veil.outputs.get('Shader')
    if sh_in is None or sh_out is None:
        return None
    in_links = list(getattr(sh_in, 'links', ()))
    out_links = list(getattr(sh_out, 'links', ()))
    if len(in_links) != 1 or len(out_links) != 1:
        return None
    up_link = in_links[0]
    dn_link = out_links[0]
    out_node = dn_link.to_node
    out_sock = dn_link.to_socket
    if (getattr(out_node, 'type', None) != 'OUTPUT_MATERIAL'
            or not getattr(out_node, 'is_active_output', True)
            or getattr(out_sock, 'name', '') != 'Surface'
            or len(list(getattr(out_sock, 'links', ()))) != 1):
        return None
    bc_in = veil.inputs.get('Base Color')
    if bc_in is not None and getattr(bc_in, 'is_linked', False):
        bc_links = list(getattr(bc_in, 'links', ()))
        if len(bc_links) != 1:
            return None
        bc_from = bc_links[0].from_node
        if bc_from is None or getattr(bc_from, 'id_data', tree) != tree:
            return None
        bc_name = getattr(bc_from, 'name', '')
        if bc_name not in {'mmd_shader', 'mmd_base_tex'} and bc_from not in set(tree.nodes):
            return None
    raw_prev = mat.get('zzz_veil_prev_state')
    if not raw_prev:
        return None
    try:
        prev_state = json.loads(raw_prev) if isinstance(raw_prev, str) else dict(raw_prev)
    except (ValueError, TypeError):
        return None
    if not isinstance(prev_state, dict):
        return None
    if hasattr(mat, 'blend_method'):
        prev_blend = prev_state.get('blend_method') or prev_state.get('surface_render_method')
    elif hasattr(mat, 'surface_render_method'):
        prev_blend = prev_state.get('surface_render_method') or prev_state.get('blend_method')
    else:
        prev_blend = 'OPAQUE'
    if prev_blend is None:
        return None
    prev_cull = bool(prev_state.get('use_backface_culling', mat.use_backface_culling))
    return (veil, up_link.from_node, up_link.from_socket, out_node, out_sock, prev_blend, prev_cull)


def shader_state_data(parts, *, normalize_scene=True):
    """Authored renderer contract; native Morph INSTANCE inputs remain live."""
    rows = []
    graph_cache, graph_contents = {}, {}
    for slot, ob in sorted(parts.items()):
        mask_names = ('GN_Outline', 'OutlineMask')
        masks = {name: [] for name in mask_names}
        wanted = {}
        for name in mask_names:
            grp = ob.vertex_groups.get(name)
            if grp is not None:
                wanted[grp.index] = name
        # One pass over the vertices for every mask group instead of one pass per mask.
        if wanted:
            for v in ob.data.vertices:
                index = v.index
                for g in v.groups:
                    name = wanted.get(g.group)
                    if name is not None:
                        masks[name].append((index, float(g.weight)))
        stack = []
        for mod in ob.modifiers:
            item = [mod.name, mod.type, mod.show_viewport, mod.show_render]
            if mod.type == 'ARMATURE':
                item += [mod.object.name if mod.object else None, mod.use_vertex_groups,
                         mod.use_bone_envelopes, mod.use_deform_preserve_volume,
                         mod.vertex_group, mod.invert_vertex_group]
            stack.append(item)
        rows.append((slot, 'renderer_masks_and_stack', digest(masks), stack))
        rows.append((slot, 'material_slots', [(index, mat.name if mat else None,
                     int(mat.mmd_material.material_id) if mat and hasattr(mat, 'mmd_material') else None,
                     mat.get('zzz_material_uid') if mat else None) for index, mat in enumerate(ob.data.materials)]))
        for index, mat in enumerate(ob.data.materials):
            expected = ob.get('zzz_material_ref_' + str(index))
            if expected is not None and expected != mat:
                raise RuntimeError('原材质槽引用已被替换: ' + ob.name + '/' + str(index))
            if mat is None or not mat.get('zzz_owner'):
                continue
            if not mat.use_nodes or mat.node_tree is None:
                raise RuntimeError('材质节点树已关闭或缺失: ' + mat.name)
            native = mat.node_tree.nodes.get('mmd_shader')
            expected_tree = mat.get('zzz_native_tree_ref')
            if native is None or native.type != 'GROUP' or expected_tree is None or native.node_tree != expected_tree:
                raise RuntimeError('原生材质 Morph 桥组身份被替换: ' + mat.name)
            if native.mute:
                raise RuntimeError('原生材质 Morph 桥组被静音: ' + mat.name)
            rows.append((slot, mat.name, 'native_bridge_structure', _graph_cached(native.node_tree, graph_cache, graph_contents, normalize_scene=normalize_scene)))
            tint_control = eye_shadow_tint_input(mat)
            if tint_control is not None and not all(math.isfinite(float(x)) and 0. <= float(x) <= 1. for x in tint_control.default_value):
                raise RuntimeError('目影透射颜色必须是有限的0..1 RGB(A): ' + mat.name)
            veil_info = _managed_light_veil(mat)
            veil_node = veil_info[0] if veil_info is not None else None
            nodes = sorted((n for n in mat.node_tree.nodes if n.name.startswith('ZZZ_') and n != veil_node), key=lambda n: n.name)
            mat_sidxs = _socket_index_map(mat.node_tree)
            authored = []
            for n in nodes:
                node_editable = editable_inputs_spec(n.node_tree) if (getattr(n, 'type', None) == 'GROUP' and getattr(n, 'node_tree', None) is not None) else {}
                defaults = []
                for socket in n.inputs:
                    if hasattr(socket, 'default_value') and not socket.is_linked:
                        if tint_control is not None and socket == tint_control:
                            # One explicit user-facing transmittance control. Its
                            # socket identity and every link/node remain protected.
                            defaults.append((_fast_socket_key(socket, mat_sidxs), {'live_eye_shadow_transmittance': True}))
                            continue
                        if socket.name in node_editable:
                            _validate_editable_value(socket.name, node_editable[socket.name], socket.default_value)
                            defaults.append((_fast_socket_key(socket, mat_sidxs), {'live_editable': socket.name}))
                            continue
                        value = socket.default_value
                        if not isinstance(value, (str, bool, int, float)):
                            value = {'id':value.name} if hasattr(value, 'name') else list(value)
                        defaults.append((_fast_socket_key(socket, mat_sidxs), value))
                props = {p:getattr(n,p) for p in ('operation','blend_type','use_clamp','convert_from','convert_to',
                         'vector_type','mute','domain','transform_space','is_active_output','attribute_name') if hasattr(n,p)}
                authored.append((n.name, n.bl_idname, props, defaults,
                                 _graph_cached(n.node_tree, graph_cache, graph_contents, normalize_scene=normalize_scene) if getattr(n,'node_tree',None) else None))
            node_set = set(nodes)
            link_rows = [
                (l.from_node.name, _fast_socket_key(l.from_socket, mat_sidxs),
                 l.to_node.name, _fast_socket_key(l.to_socket, mat_sidxs))
                for l in mat.node_tree.links
                if (l.from_node in node_set or l.to_node in node_set)
                and l.from_node != veil_node and l.to_node != veil_node
            ]
            if veil_info is not None:
                _, up_node, up_sock, out_node, out_sock, eff_blend, eff_cull = veil_info
                if up_node in node_set or out_node in node_set:
                    link_rows.append((
                        up_node.name, _fast_socket_key(up_sock, mat_sidxs),
                        out_node.name, _fast_socket_key(out_sock, mat_sidxs),
                    ))
            else:
                eff_blend, eff_cull = surface_blend_mode(mat), mat.use_backface_culling
            rows.append((slot, mat.name, 'live_morph_wrapper', eff_blend, eff_cull,
                         authored, sorted(link_rows)))
        for mod in ob.modifiers:
            if mod.type == 'NODES' and mod.node_group and mod.node_group.get('zzz_owner'):
                mod_editable = editable_inputs_spec(mod.node_group)
                if mod_editable and hasattr(mod.node_group, 'interface'):
                    for item in mod.node_group.interface.items_tree:
                        if getattr(item, 'in_out', '') == 'INPUT' and item.name in mod_editable and gn_mod_has_input(mod, item.identifier):
                            _validate_editable_value(item.name, mod_editable[item.name], gn_mod_get_input(mod, item.identifier))
                rows.append((slot, 'GN', _graph_cached(mod.node_group, graph_cache, graph_contents, normalize_scene=normalize_scene), mod.show_viewport, mod.show_render))
    return rows


def shader_state(parts, *, normalize_scene=True):
    return digest(shader_state_data(parts, normalize_scene=normalize_scene))


def shader_state_matches(parts, expected):
    if not expected:
        return False
    if shader_state(parts, normalize_scene=True) == expected:
        return True
    return shader_state(parts, normalize_scene=False) == expected


def _outgoing_links(comp_tree, node):
    links = getattr(comp_tree, 'links', None)
    if links is not None:
        return [lk for lk in links if lk.from_node == node]
    out = []
    for socket in getattr(node, 'outputs', ()):
        out.extend(getattr(socket, 'links', ()))
    return out


def is_managed_sleeping_eye_layer(scene, comp_tree, layer):
    """判定眼部视图层是否处于插件受管的安全休眠态（仅在此态允许 layer.use=False）。"""
    if layer is None or layer.use or not bool(layer.get(PAUSED_EYE_PROP)) or not bool(layer.use_pass_z):
        return False
    if comp_tree is None or comp_tree.get('zzz_role') != 'ZZZ_Compositor':
        return False
    if getattr(getattr(getattr(scene, 'render', None), 'image_settings', None), 'file_format', '') == 'OPEN_EXR_MULTILAYER':
        return False
    matched = [
        n for n in comp_tree.nodes
        if n.type == 'R_LAYERS' and n.scene == scene and n.layer == layer.name
    ]
    if len(matched) != 1:
        return False
    out_links = _outgoing_links(comp_tree, matched[0])
    if not out_links:
        return False
    target_names = set()
    target_node = None
    for lk in out_links:
        to_node = getattr(lk, 'to_node', None)
        if to_node is None or getattr(to_node, 'type', None) != 'GROUP':
            return False
        if not (to_node.name == 'ZZZ_EyeThrough' or to_node.name.startswith('ZZZ_EyeThrough_')):
            return False
        target_names.add(to_node.name)
        target_node = to_node
    if len(target_names) != 1 or target_node is None:
        return False
    inputs = getattr(target_node, 'inputs', None)
    if inputs is None:
        return False
    for socket_name in ('EyeOpacity', 'BrowOpacity'):
        sock = inputs.get(socket_name)
        if sock is None or getattr(sock, 'is_linked', False):
            return False
        try:
            value = float(sock.default_value)
        except (TypeError, ValueError, AttributeError):
            return False
        if not math.isfinite(value) or value > EYE_SLEEP_EPSILON:
            return False
    return True


def _check_render_compositor(scene, compositor):
    comp_tree = scene_compositor_tree(scene)
    if not scene.render.use_compositing or comp_tree is None:
        raise RuntimeError('双层合成器被关闭')
    required = {'ViewLayer'}
    required.update(layer.name for layer in scene.view_layers
                    if layer.name == 'Eye' or layer.name.startswith('ZZZ_Eye_'))
    for name in required:
        layer = scene.view_layers.get(name)
        if name == 'ViewLayer':
            if layer is None or not layer.use or not layer.use_pass_z:
                raise RuntimeError('必需渲染层或深度通道被关闭: ' + name)
        else:
            if layer is None or not layer.use_pass_z:
                raise RuntimeError('必需渲染层或深度通道被关闭: ' + name)
            if not layer.use and not is_managed_sleeping_eye_layer(scene, comp_tree, layer):
                raise RuntimeError('必需渲染层或深度通道被关闭: ' + name)
    if compositor and digest(graph_state(comp_tree)) != compositor:
        raise RuntimeError('已配置的双层合成链路被修改；请回退后重新配置')
    rlayers = [n for n in comp_tree.nodes if n.type == 'R_LAYERS']
    if not required.issubset({n.layer for n in rlayers}) or any(n.scene != scene for n in rlayers):
        raise RuntimeError('合成器引用了其它场景或缺少眼层')
    if not any(n.type in {'COMPOSITE', 'GROUP_OUTPUT'} and n.inputs and n.inputs[0].is_linked for n in comp_tree.nodes):
        raise RuntimeError('合成器输出已断开')

def configured_graph_matches(scene, *, authored=False):
    """Validate the configured graph baseline before allowing preview shortcuts."""
    try:
        from .characters import list_characters, slot_parts

        members = list_characters(scene)
        if not members or any(member.error for member in members):
            return False
        runs = [json.loads(member.root['zzz_run']) for member in members]
        compositor = scene.get('zzz_compositor_digest') or runs[0].get('compositor')
        if not compositor or (len(members) > 1 and not scene.get('zzz_compositor_digest')):
            return False
        _check_render_compositor(scene, compositor)
        for member, run in zip(members, runs):
            meshes = slot_parts(scene, member.owner)
            layer_name = run.get('eye_layer', 'Eye')
            if scene.view_layers.get(layer_name) is None or not shader_state_matches(meshes, member.root.get('zzz_member_shader', run.get('shader'))):
                return False
            if authored:
                from .dependencies import verify_retained_images
                verify_retained_images(run.get('retained_images', []))
                if mesh_state(meshes) != run.get('mesh'):
                    return False
                for path, expected in run.get('resource_hashes', {}).items():
                    if not Path(path).is_file() or file_hash(path) != expected:
                        return False
        return True
    except (RuntimeError, ValueError, ReferenceError, TypeError, KeyError, AttributeError, OSError):
        return False


def active_images(parts):
    from .dependencies import active_images as reachable
    return reachable(parts)


def scene_gate(scene, parts, groups, keep, collections, root, arm, compositor=None, *, eye_layer="Eye"):
    """Required dependency checks while allowing normal VMD/camera/light edits."""
    import bpy
    from mathutils import Vector
    if scene.camera is None or scene.camera.type != 'CAMERA' or scene.camera.name not in scene.objects:
        raise RuntimeError('渲染相机丢失或不属于当前场景')
    _check_render_compositor(scene, compositor)
    from .dependencies import compositor_images
    for cim in compositor_images(scene):
        if not (cim.packed_file or cim.source == 'GENERATED') or min(cim.size) <= 0:
            raise RuntimeError('合成器后期 LUT 贴图未打包或已损坏: ' + cim.name)
    def find(layer, collection):
        if layer.collection == collection:
            return layer
        for child in layer.children:
            result = find(child, collection)
            if result is not None:
                return result
        return None
    main_layer = scene.view_layers.get('ViewLayer')
    eye_vl = scene.view_layers.get(eye_layer)
    if main_layer is None or eye_vl is None:
        raise RuntimeError('必需渲染视图层缺失: ' + ('ViewLayer' if main_layer is None else eye_layer))
    for key, col in collections.items():
        main = find(main_layer.layer_collection, col)
        eye = find(eye_vl.layer_collection, col)
        if col.hide_render or col.hide_viewport or main is None or eye is None or main.exclude or main.holdout:
            raise RuntimeError('必需角色集合被关闭/移出/设为遮罩: ' + key)
        if key == 'Collection' and (not eye.holdout or eye.exclude):
            raise RuntimeError('眼层主角色 holdout 配置被修改')
        if key == 'Hair' and not eye.exclude:
            raise RuntimeError('眼层头发排除配置被修改')
        if key == 'Eye' and (eye.exclude or eye.holdout):
            raise RuntimeError('眼层眼睛集合被关闭')
    gn = groups['LightHead']
    sun = current_light(gn, keep['Sun'])   # the user may have picked another sun as main light
    if sun is None or sun.name not in scene.objects or sun.type != 'LIGHT' or sun.data.type != 'SUN' or sun.hide_render or sun.hide_viewport:
        raise RuntimeError('必需 Sun 灯光被删除/关闭')
    face_sun = current_face_light(gn, sun)
    if face_sun is None or face_sun.name not in scene.objects or face_sun.type != 'LIGHT' or face_sun.data.type != 'SUN' or face_sun.hide_render or face_sun.hide_viewport:
        raise RuntimeError('必需面部 Sun 灯光被删除/关闭')
    drivers = list(gn.animation_data.drivers) if gn.animation_data else []
    targets = [t for f in drivers for v in f.driver.variables for t in v.targets]
    if len(drivers) != 4 or len(targets) != 4 or any(t.id != sun.data for t in targets):
        raise RuntimeError('Sun 驱动目标不正确')
    center = keep['HeadCenter']
    anchor = center.parent
    head = head_bone(arm)
    if anchor is None:
        raise RuntimeError('渲染头坐标丢失')
    if anchor.get('zzz_head_fallback'):
        if anchor.parent != arm or anchor.hide_viewport:
            raise RuntimeError('通用坐标后备框架被关闭或改绑')
    else:
        cons = [c for c in anchor.constraints if c.type == 'CHILD_OF' and c.target == arm and head is not None and c.subtarget == head.name and not c.mute and abs(c.influence-1) < 1e-6]
        if len(cons) != 1 or anchor.hide_viewport:
            raise RuntimeError('头部跟随约束被关闭或改绑')
    for name, offset in {'HeadCenter': (0,0,0), 'HeadForward': (0,-.05,0), 'HeadRight': (-.05,0,0)}.items():
        ob = keep[name]
        if ob.parent != anchor or ob.hide_viewport or len(ob.constraints) or (ob.location-Vector(offset)).length > 1e-6:
            raise RuntimeError('头部辅助对象被关闭/改绑: ' + name)
    main_layer.update()
    if head is not None and not anchor.get('zzz_head_fallback') and (center.matrix_world.translation - (arm.matrix_world @ head.head)).length > 1e-4:
        raise RuntimeError('头部坐标没有正确跟随当前姿态')
    return shader_gate(scene, parts, groups, root, arm, eye_layer=eye_layer)


def shader_gate(scene, parts, groups, root, arm, *, eye_layer="Eye"):
    import bpy
    main_layer = scene.view_layers.get('ViewLayer')
    eye_vl = scene.view_layers.get(eye_layer)
    if main_layer is None or eye_vl is None:
        raise RuntimeError('必需渲染视图层缺失: ' + ('ViewLayer' if main_layer is None else eye_layer))
    expected = {('Normal', 'COLOR'), ('Rim', 'COLOR'), ('Hair', 'VALUE'), ('Avatar', 'VALUE')}
    if not expected.issubset({(a.name, a.type) for a in main_layer.aovs}):
        raise RuntimeError('主渲染层 AOV 不完整')
    if not {('Eye', 'VALUE'), ('Eyebrow', 'VALUE')}.issubset({(a.name, a.type) for a in eye_vl.aovs}):
        raise RuntimeError('眼层 AOV 不完整')
    images = active_images(parts)
    if not all((im.packed_file or im.source == 'GENERATED') and im.size[0] > 0 for im in images):
        raise RuntimeError('实际参与渲染的贴图未打包或解码失败；拒绝报告成功')
    gn = groups['LightHead']
    drivers = list(gn.animation_data.drivers) if gn.animation_data else []
    if len(drivers) != 4 or not all(f.is_valid for f in drivers):
        raise RuntimeError('Sun 的四个几何灯光驱动无效')
    visible = [o for o in parts.values() if not o.hide_render]
    with bpy.context.temp_override(scene=scene, view_layer=main_layer):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for ob in visible:
            ev = ob.evaluated_get(depsgraph)
            me = ev.to_mesh()
            if me is None:
                raise RuntimeError(ob.name + ' 无法求值网格（请确认部件未被视图隐藏或数据损坏）')
            try:
                for name in ('LightDirectionWS', 'FaceLightDirectionWS', 'LightColor', 'HeadCenter', 'HeadForward', 'HeadRight'):
                    if name not in me.attributes:
                        raise RuntimeError(ob.name + ' 缺失属性 ' + name)
            finally:
                ev.to_mesh_clear()
    return {'verdict': 'pass', 'scope': 'shader resources/AOV/head-light attributes only; not collision or topology certificate',
            'render_parts': len(visible), 'active_packed_images': len(images), 'bones': len(arm.data.bones),
            'physics_built': bool(root.mmd_root.is_built)}
