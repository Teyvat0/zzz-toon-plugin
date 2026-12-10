# SPDX-License-Identifier: GPL-3.0-or-later
"""几何拓扑叠层证明与 MME 重复加层阻断判定。"""
from __future__ import annotations
import math
from pathlib import Path
from collections import Counter
from .common import _static_image, np

def _exact_vector(value, size):
    result=tuple(map(float,value))
    if len(result)!=size or not all(map(math.isfinite,result)):
        raise ValueError('non-finite or incomplete geometry vector')
    return result


def _normal_corners(me, vertex_keys):
    """Normal-space proof without comparing Blender's decoded runtime cache.

    Flat polygons have a geometry-defined space. Smooth fans use *the same source
    point and connected fan*, not a claimed isomorphism of separate smooth fans:
    equal INT16_2D values alone do not prove equal normal spaces. This admits real
    shared-topology duplicates with custom normals but fails closed on unproved
    separately authored fan equivalence, including coincident split points.
    """
    attributes=me.attributes
    has_fast = (np is not None and hasattr(me.edges, 'foreach_get')
                and hasattr(me.loops, 'foreach_get') and hasattr(me.polygons, 'foreach_get'))
    def values(name, data_type, domain, length, default):
        attribute=attributes.get(name)
        if attribute is None:return [default]*length
        if (attribute.data_type,attribute.domain,len(attribute.data))!=(data_type,domain,length):
            raise ValueError('unsupported normal attribute '+name)
        if has_fast and hasattr(attribute.data, 'foreach_get') and length:
            if data_type=='INT16_2D':
                buf=np.empty(length*2,dtype=np.int32)
                attribute.data.foreach_get('value',buf)
                if buf.min()<-32768 or buf.max()>32767:
                    raise ValueError('invalid authored signed-short2 normal')
                return [tuple(pair) for pair in buf.reshape(length,2).tolist()]
            buf=np.empty(length,dtype=np.bool_)
            attribute.data.foreach_get('value',buf)
            return buf.tolist()
        if data_type=='INT16_2D':
            result=[tuple(int(v) for v in item.value) for item in attribute.data]
            if any(len(v)!=2 or any(x < -32768 or x > 32767 for x in v) for v in result):
                raise ValueError('invalid authored signed-short2 normal')
            return result
        return [bool(item.value) for item in attribute.data]
    n_edges, n_loops, n_polys = len(me.edges), len(me.loops), len(me.polygons)
    custom=values('custom_normal','INT16_2D','CORNER',n_loops,None)
    if bool(me.has_custom_normals)!=any(v is not None for v in custom):
        raise ValueError('incomplete authored custom-normal evidence')
    sharp_edge=values('sharp_edge','BOOLEAN','EDGE',n_edges,False)
    sharp_face=values('sharp_face','BOOLEAN','FACE',n_polys,False)
    incident={};edge_users={};corners={};smooth={};poly_loops=[]
    if has_fast:
        ev_buf=np.empty(n_edges*2,dtype=np.int32)
        if n_edges: me.edges.foreach_get('vertices',ev_buf)
        e0_l=ev_buf[0::2].tolist();e1_l=ev_buf[1::2].tolist()
        lv_buf=np.empty(n_loops,dtype=np.int32);le_buf=np.empty(n_loops,dtype=np.int32)
        if n_loops:
            me.loops.foreach_get('vertex_index',lv_buf)
            me.loops.foreach_get('edge_index',le_buf)
        loop_vi=lv_buf.tolist();loop_ei=le_buf.tolist()
        ls_buf=np.empty(n_polys,dtype=np.int32);lt_buf=np.empty(n_polys,dtype=np.int32);sm_buf=np.empty(n_polys,dtype=np.bool_)
        if n_polys:
            me.polygons.foreach_get('loop_start',ls_buf)
            me.polygons.foreach_get('loop_total',lt_buf)
            me.polygons.foreach_get('use_smooth',sm_buf)
            if int(lt_buf.min())<3:
                raise ValueError('invalid polygon normal topology')
        ls_l=ls_buf.tolist();lt_l=lt_buf.tolist();sm_l=sm_buf.tolist()
        for pi in range(n_polys):
            ls=ls_l[pi];lt=lt_l[pi]
            loops=tuple(range(ls,ls+lt))
            poly_loops.append(loops)
            is_smooth=sm_l[pi] and not sharp_face[pi]
            smooth[pi]=is_smooth
            for n in range(lt):
                li=loops[n];vi=loop_vi[li];next_vi=loop_vi[loops[(n+1)%lt]];ei=loop_ei[li]
                e0=e0_l[ei];e1=e1_l[ei]
                if not ((e0==vi and e1==next_vi) or (e0==next_vi and e1==vi)):
                    raise ValueError('invalid edge/corner normal provenance')
                edge_users.setdefault(ei,[]).append((pi,li))
                incident.setdefault(vi,[]).append((pi,li))
                if not is_smooth:
                    polygon_key=tuple(vertex_keys[loop_vi[q]] for q in loops[n:]+loops[:n])
                    corners[li]=('flat',polygon_key,custom[li])
    else:
        edge_sets=[set(e.vertices) for e in me.edges]
        loop_vi=[l.vertex_index for l in me.loops]
        loop_ei=[l.edge_index for l in me.loops]
        for pi,polygon in enumerate(me.polygons):
            loops=tuple(polygon.loop_indices)
            poly_loops.append(loops)
            m=len(loops)
            if m<3:raise ValueError('invalid polygon normal topology')
            is_smooth=bool(polygon.use_smooth) and not sharp_face[pi]
            smooth[pi]=is_smooth
            for n,li in enumerate(loops):
                vi=loop_vi[li];next_vi=loop_vi[loops[(n+1)%m]];ei=loop_ei[li]
                if edge_sets[ei]!={vi,next_vi}:
                    raise ValueError('invalid edge/corner normal provenance')
                edge_users.setdefault(ei,[]).append((pi,li))
                incident.setdefault(vi,[]).append((pi,li))
                if not is_smooth:
                    # A full oriented polygon (not just a tessellation triangle) defines
                    # a flat corner's normal space under later deformation as well.
                    polygon_key=tuple(vertex_keys[loop_vi[q]] for q in loops[n:]+loops[:n])
                    corners[li]=('flat',polygon_key,custom[li])
    for vi,uses in incident.items():
        remaining={pi:li for pi,li in uses if smooth[pi]}
        while remaining:
            first=next(iter(remaining));stack=[first];component={}
            while stack:
                pi=stack.pop()
                if pi not in remaining:continue
                li=remaining.pop(pi);component[pi]=li
                loops=poly_loops[pi];n=loops.index(li)
                for ei in (loop_ei[li],loop_ei[loops[n-1]]):
                    # Nonmanifold edges are split normal boundaries in Blender;
                    # do not invent a connection across their coincident faces.
                    users=edge_users[ei]
                    if not sharp_edge[ei] and len(users)==2:
                        stack.extend(p for p,_ in users if p in remaining)
            fan=min(component.values())
            for li in component.values():corners[li]=('smooth-source-fan',vi,fan,custom[li])
    if len(corners)!=n_loops:raise ValueError('incomplete normal corner provenance')
    return corners


def _material_geometry(meshes, *, binding_only=False, only_pointers=None):
    """Exact oriented CORNER multisets, scoped to the SAME original object.

    binding_only proves a source position/UV-to-data-family association, NOT
    animation-equivalent duplicate surfaces and NEVER permission to hide a layer.

    No rounding, welding, reverse-winding match, or set conversion. All UV layers,
    weights (including native UV/SDEF groups) and every shape-key coordinate and
    relation participate. A different object is deliberately not a proven donor:
    rest-world coincidence cannot prove equal parents/modifiers/drivers over time.
    Unsupported/incomplete reads invalidate the whole material, never just the bad
    triangle. This is evidence for a conservative policy, not an MME emulator.
    """
    target_ptrs = set(only_pointers) if only_pointers is not None else None
    bymat={};vertex_ids={}
    for object_index,ob in enumerate(meshes):
        me=ob.data
        pointers={m.as_pointer() for m in me.materials if m is not None}
        if target_ptrs is not None and not (pointers & target_ptrs):
            # Native separation leaves many parts without a requested material; reading
            # their geometry would be pure overhead because nothing can be emitted.
            continue
        for pointer in pointers:
            bymat.setdefault(pointer,{'triangles':Counter(),'blockers':[]})
        try:
            # Arbitrary mesh/key drivers, evaluated GN, and non-native deformers
            # can distinguish coincident vertices. Their semantics are not proved.
            if not binding_only:
                if any(getattr(data,'animation_data',None) for data in (me,getattr(me,'shape_keys',None))):
                    raise ValueError('mesh/key animation or drivers not proved')
                if any(mod.type!='ARMATURE' for mod in ob.modifiers):
                    raise ValueError('non-armature modifier semantics not proved')
            uv_layers=list(me.uv_layers)
            if not uv_layers:
                raise ValueError('no complete UV layer evidence')
            uv_meta=(me.uv_layers.active_index,tuple((u.name,bool(u.active_render)) for u in uv_layers))
            if any(len(u.data)!=len(me.loops) for u in uv_layers):
                raise ValueError('incomplete UV corner data')
            keys=me.shape_keys if not binding_only else None;blocks=list(keys.key_blocks) if keys else []
            if keys:
                shape_meta=(bool(keys.use_relative),float(keys.eval_time),tuple(
                    (k.name,k.relative_key.name if k.relative_key else None,k.vertex_group,
                     k.interpolation,float(k.frame),bool(k.mute),float(k.value),
                     float(k.slider_min),float(k.slider_max)) for k in blocks))
                if any(len(k.data)!=len(me.vertices) for k in blocks):
                    raise ValueError('incomplete shape-key vertex data')
            else:shape_meta=None
            n_v, n_l = len(me.vertices), len(me.loops)
            has_fast = np is not None and hasattr(me.vertices, 'foreach_get') and hasattr(me.loops, 'foreach_get')
            group_names = [g.name for g in ob.vertex_groups]
            if has_fast:
                co_buf = np.empty(n_v * 3, dtype=np.float32)
                if n_v:
                    me.vertices.foreach_get('co', co_buf)
                    if not np.isfinite(co_buf).all():
                        raise ValueError('non-finite or incomplete geometry vector')
                co_rows = [tuple(row) for row in co_buf.reshape(n_v, 3).tolist()]
                kb_rows = []
                for k in blocks:
                    kb = np.empty(n_v * 3, dtype=np.float32)
                    if n_v:
                        k.data.foreach_get('co', kb)
                        if not np.isfinite(kb).all():
                            raise ValueError('non-finite or incomplete geometry vector')
                    kb_rows.append([tuple(row) for row in kb.reshape(n_v, 3).tolist()])
                if binding_only:
                    vertex_keys = [vertex_ids.setdefault((co_row, (), ()), len(vertex_ids)) for co_row in co_rows]
                else:
                    vertex_keys = []
                    for vi, v in enumerate(me.vertices):
                        members = v.groups
                        if not len(members):
                            weights = ()
                        elif len(members) == 1:
                            single = members[0]
                            w = float(single.weight)
                            if not (math.isfinite(w) and 0. <= w <= 1.):
                                raise ValueError('invalid vertex-group weight')
                            weights = ((group_names[single.group], w),)
                        else:
                            weights = tuple(sorted((group_names[g.group], float(g.weight)) for g in members))
                            if not all(math.isfinite(w) and 0. <= w <= 1. for _, w in weights):
                                raise ValueError('invalid vertex-group weight')
                        value = (co_rows[vi], weights, tuple(kr[vi] for kr in kb_rows))
                        vertex_keys.append(vertex_ids.setdefault(value, len(vertex_ids)))
                normals = _normal_corners(me, vertex_keys) if not binding_only else None
                uv_lists = []
                for u in uv_layers:
                    uv_buf = np.empty(n_l * 2, dtype=np.float32)
                    if n_l:
                        u.data.foreach_get('uv', uv_buf)
                        if not np.isfinite(uv_buf).all():
                            raise ValueError('non-finite or incomplete geometry vector')
                    uv_lists.append([tuple(pair) for pair in uv_buf.reshape(n_l, 2).tolist()])
                lv_buf = np.empty(n_l, dtype=np.int32)
                if n_l:
                    me.loops.foreach_get('vertex_index', lv_buf)
                loop_vi_l = lv_buf.tolist()
            else:
                vertex_keys = []
                for vi, v in enumerate(me.vertices):
                    weights = tuple(sorted((group_names[g.group], float(g.weight)) for g in v.groups)) if not binding_only else ()
                    if not all(math.isfinite(w) and 0. <= w <= 1. for _, w in weights):
                        raise ValueError('invalid vertex-group weight')
                    value = (_exact_vector(v.co, 3), weights, tuple(_exact_vector(k.data[vi].co, 3) for k in blocks))
                    # Intern full exact tuples, rather than hash rounded coordinates.
                    vertex_keys.append(vertex_ids.setdefault(value, len(vertex_ids)))
                normals = _normal_corners(me, vertex_keys) if not binding_only else None
                uv_lists = [[_exact_vector(d.uv, 2) for d in u.data] for u in uv_layers]
                loop_vi_l = [l.vertex_index for l in me.loops]
            me.calc_loop_triangles()
            mats_l = list(me.materials)
            mat_ptrs = [m.as_pointer() if m is not None else 0 for m in mats_l]
            pending = {pointer: Counter() for pointer in pointers}
            if has_fast and hasattr(me.loop_triangles, 'foreach_get'):
                n_tris = len(me.loop_triangles)
                if n_tris:
                    tri_loops = np.empty(n_tris * 3, dtype=np.int32)
                    tri_verts = np.empty(n_tris * 3, dtype=np.int32)
                    tri_mi = np.empty(n_tris, dtype=np.int32)
                    me.loop_triangles.foreach_get('loops', tri_loops)
                    me.loop_triangles.foreach_get('vertices', tri_verts)
                    me.loop_triangles.foreach_get('material_index', tri_mi)
                    if not np.array_equal(lv_buf[tri_loops], tri_verts):
                        raise ValueError('incomplete triangle corner provenance')
                    tri_ptrs = np.array(mat_ptrs, dtype=np.int64)[tri_mi]
                    if target_ptrs is not None:
                        keep = np.isin(tri_ptrs, list(target_ptrs))
                    else:
                        keep = tri_ptrs != 0
                    if keep.any():
                        f_ptrs = tri_ptrs[keep].tolist()
                        f_verts = tri_verts.reshape(n_tris, 3)[keep].tolist()
                        f_loops = tri_loops.reshape(n_tris, 3)[keep].tolist()
                        n_uv = len(uv_lists)
                        uv0 = uv_lists[0]
                        for ptr, (v0, v1, v2), (l0, l1, l2) in zip(f_ptrs, f_verts, f_loops):
                            if n_uv == 1:
                                u0, u1, u2 = (uv0[l0],), (uv0[l1],), (uv0[l2],)
                            else:
                                u0 = tuple(ul[l0] for ul in uv_lists)
                                u1 = tuple(ul[l1] for ul in uv_lists)
                                u2 = tuple(ul[l2] for ul in uv_lists)
                            if normals is not None:
                                c0 = (vertex_keys[v0], u0, normals[l0])
                                c1 = (vertex_keys[v1], u1, normals[l1])
                                c2 = (vertex_keys[v2], u2, normals[l2])
                            else:
                                c0 = (vertex_keys[v0], u0, None)
                                c1 = (vertex_keys[v1], u1, None)
                                c2 = (vertex_keys[v2], u2, None)
                            if c0 <= c1 and c0 <= c2:
                                oriented = (c0, c1, c2)
                            elif c1 <= c0 and c1 <= c2:
                                oriented = (c1, c2, c0)
                            else:
                                oriented = (c2, c0, c1)
                            key = (object_index, uv_meta, shape_meta, oriented)
                            pending[ptr][key] += 1
            else:
                for tri in me.loop_triangles:
                    ptr = mat_ptrs[tri.material_index]
                    if not ptr or (target_ptrs is not None and ptr not in target_ptrs): continue
                    loops = tuple(tri.loops); vertices = tuple(tri.vertices)
                    if len(loops) != 3 or len(vertices) != 3 or any(loop_vi_l[li] != vi for li, vi in zip(loops, vertices)):
                        raise ValueError('incomplete triangle corner provenance')
                    corners = tuple((vertex_keys[vi], tuple(ul[li] for ul in uv_lists), normals[li] if normals is not None else None)
                                    for vi, li in zip(vertices, loops))
                    # Cyclic rotations are equal; reversed winding is NOT equal.
                    oriented = min(corners[n:] + corners[:n] for n in range(3))
                    key = (object_index, uv_meta, shape_meta, oriented)
                    pending[ptr][key] += 1
            for pointer, triangles in pending.items(): bymat[pointer]['triangles'].update(triangles)
        except (AttributeError,IndexError,KeyError,RuntimeError,TypeError,ValueError,OverflowError) as exc:
            for pointer in pointers:bymat[pointer]['blockers'].append(str(exc))
    return bymat


def _json_identity(md, overrides):
    # Paths, not stems: two separate JSON files with the same basename are still
    # two independent states. Overrides are part of the binding identity too.
    return (str(Path(md.path).resolve()),tuple(sorted(overrides.items())))


def _duplicate_families(own, families, *, geometry_field='geometry'):
    """Consider ALL pre-ranking compatible JSON bindings, not just chosen rows.

    The overlay must be a nonempty exact multiset subset of ONE family. Donor
    surplus is OK (a pass may cover a subset); overlay surplus is never OK. Each
    original material is counted once per family even if its slot is repeated.
    """
    matches=[]
    if not own or own['blockers'] or not own['triangles']:return matches
    own_total=sum(own['triangles'].values())
    for identity,entry in families.items():
        covered=Counter()
        for geometry in entry[geometry_field].values():
            if not geometry['blockers']:covered.update(geometry['triangles'])
        # A multiset can only contain own when the donor total is at least as large;
        # this rejects most families without building a Counter difference.
        if sum(covered.values()) < own_total:
            continue
        if not (own['triangles']-covered):
            matches.append((identity,entry))
    return matches


def _prefer_base_variant(matches):
    """Collapse a base JSON and its `_T` transparent-pass twin to the base.

    Data basis: the twin carries the same D/N/M/A textures and differs only in render
    state (blend/render-type fields). When the exact binding covers both, the base JSON
    is the surface; the twin is never preferred. Different texture families never collapse.
    """
    if len(matches)<2:return matches
    stems={entry['md'].stem:(identity,entry) for identity,entry in matches}
    drop=set()
    for stem in stems:
        for suffix in ('_T_UI','_T'):
            if stem.endswith(suffix):
                base=stem[:-len(suffix)]+suffix[2:] if suffix=='_T_UI' else stem[:-2]
                if base in stems and stems[base][0][1:]==stems[stem][0][1:]:
                    drop.add(stem)
    return [(i,e) for i,e in matches if e['md'].stem not in drop]


def _mme_morph_blockers(arm, material):
    """Do not hide an author-controlled material/legacy UV effect by default.

    Shape coordinates and vertex-group UV Morphs are in the corner proof. Native
    material Morphs can deliberately reveal an effect with no donor equivalent;
    DATA UV Morphs have separate indices and are not proved here. Missing native
    metadata also fails closed, rather than assuming there are no Morphs.
    """
    blockers=[]
    try:
        root=getattr(arm,'parent',None);seen=set()
        while root is not None and getattr(root,'mmd_type',None)!='ROOT':
            pointer=id(root)
            if pointer in seen:raise ValueError('cyclic MMD parent chain')
            seen.add(pointer);root=root.parent
        if root is None:raise ValueError('native MMD Morph metadata unavailable')
        metadata=root.mmd_root
        if any(getattr(m,'data_type',None)!='VERTEX_GROUP' for m in metadata.uv_morphs):
            blockers.append('legacy/unknown UV Morph storage not proved')
        for morph in metadata.material_morphs:
            for offset in morph.data:
                target=offset.material_data;numeric=int(offset.material_id)
                if numeric<0 or target is None or target==material:
                    blockers.append('material Morph can control this effect: '+morph.name)
    except (AttributeError,TypeError,ValueError) as exc:
        blockers.append(str(exc))
    if getattr(material,'animation_data',None) or getattr(getattr(material,'node_tree',None),'animation_data',None):
        blockers.append('animated/driven source material not proved')
    return list(dict.fromkeys(blockers))


def _mme_sphere_image(material):
    nodes=getattr(getattr(material,'node_tree',None),'nodes',None)
    node=nodes.get('mmd_sphere_tex') if nodes is not None else None
    image=getattr(node,'image',None)
    # The numeric ADD flag alone may be stale; require an actual decodable sphere
    # source as well. No filename/character/suffix is an admission criterion.
    try:
        if _static_image(image) and min(image.size)>0 and len(image.pixels)==int(image.size[0])*int(image.size[1])*4:
            return image
    except (AttributeError,RuntimeError,TypeError,ValueError):pass
    return None
