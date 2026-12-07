# SPDX-License-Identifier: GPL-3.0-or-later
"""Character-independent ZZZ material association.

A required JSON/texture directory supplies game parameters. Image similarity
identifies an atlas, NEVER a material identity: each PMX material is resolved
independently by semantic domain and render state. No character profiles.
"""
from __future__ import annotations
import hashlib
import math
import os
from pathlib import Path
import re
import sys
import unicodedata
from collections import Counter
from . import resources

try:
    import numpy as np
except ImportError:
    np = None

ROLES = {'body','face','hair','wing','eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}
NO_EDGE = {'eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}
FACE_ROLES = {'face','eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}


def _text(value):
    return unicodedata.normalize('NFKC',str(value or '')).casefold()


def classify_name(name):
    t = _text(name)
    word = lambda s: any(x in t for x in s)
    if word(('发带','髪飾','髮飾','发饰','髪飾り','头饰','頭飾','hair accessory','hair_accessory','hairband')):return 'body'
    if word(('目光','目ハイライト','瞳ハイライト','眼高光','eye_highlight','eyehighlight')):return 'eye_highlight'
    if word(('眼影','目影','eyeshadow','eye_shadow')):return 'eye_shadow'
    if word(('眉','睫','二重','口线','口線','痣','brow','lash','decal')):return 'eyebrow'
    if word(('目','瞳','眼','虹彩','iris','sclera','pupil','eyewhite','eye_white')) or re.search(r'(^|[_\s])eyes?([_\s]|$)',t):return 'eye'
    if word(('口','舌','齿','齒','歯','牙','mouth','tongue','tooth','teeth')):return 'mouth'
    if word(('髪','髮','头发','頭髮','头髮','前发','侧发','后发','发','hair','bangs','fringe')):return 'hair'
    if word(('翅','翼','wing','feather')):return 'wing'
    if word(('颜','顔','脸','臉','face','表情')):return 'face'
    return 'body'


def looks_transparent(name, role, pmx_alpha=1.):
    """Glass/sheer evidence for a body slot: material name token or PMX alpha < 1.

    Only a hint (the row stays user-overridable): hair/eyes/face keep their own alpha rules.
    """
    if role not in {'body','wing'}:return False
    t = _text(name)
    if any(x in t for x in ('镜片','鏡片','眼镜片','玻璃','透明','薄纱','レンズ','ガラス','lens','glass','sheer','transparent')):
        return True
    return float(pmx_alpha) < .999


def _role_is_explicit(name, role):
    # classify_name's catch-all body is NOT independent semantic evidence. A
    # nameless/general overlay must compete across all proven donor domains.
    return role!='body' or bool(re.search(r'body|torso|cloth|skin|身体|身體|躯|軀|肌|衣|服|肉|皮肤|皮膚|^体[0-9]*$',_text(name)))


def _base_image(mat):
    n = mat.node_tree.nodes.get('mmd_base_tex') if getattr(mat,'node_tree',None) else None
    return getattr(n,'image',None)


def _image_path(im):
    if im is None:return ''
    raw = im.filepath
    bpy = sys.modules.get('bpy')
    return str(Path(bpy.path.abspath(raw,library=im.library) if bpy else raw).resolve()) if raw else ''


def _file_size(path):
    """快速获取文件字节大小，兼容真实磁盘与测试虚拟文件系统。"""
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        if Path(path).is_file():
            with open(path, 'rb') as stream:
                stream.seek(0, os.SEEK_END)
                return stream.tell()
    except OSError:
        return None
    return None


def _file_sha256(path, cache):
    """懒加载并缓存文件 SHA-256，用于 Tier-0 精确图集字节匹配。"""
    key = str(Path(path).resolve())
    if key in cache:
        return cache[key]
    h = hashlib.sha256()
    with open(key, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    digest = h.hexdigest()
    cache[key] = digest
    return digest


def _build_size_hash_index(paths):
    """按文件字节大小分桶索引候选图集，仅在命中同大小桶时再算 SHA-256。"""
    buckets = {}
    for p in sorted(paths):
        sz = _file_size(p)
        if sz is not None and sz > 0:
            buckets.setdefault(sz, []).append(p)
    return buckets


def _exact_sha256_matches(source_path, size_buckets, hash_cache):
    """在同字节大小桶内做 Tier-0 精确 SHA-256 比对。"""
    if not source_path:
        return []
    src_size = _file_size(source_path)
    if src_size is None:
        return []
    candidates = size_buckets.get(src_size)
    if not candidates:
        return []
    try:
        src_digest = _file_sha256(source_path, hash_cache)
    except OSError:
        return []
    matches = []
    for cand in candidates:
        try:
            if _file_sha256(cand, hash_cache) == src_digest:
                matches.append(cand)
        except OSError:
            continue
    return matches


def _appearance_prefix_warnings(entries):
    """检测同目录下多套主要外观前缀并给出温和诊断提示（绝不作准入或筛选）。"""
    prefixes = {}
    for md in entries:
        stem = re.sub(r'^mat_', '', md.stem, flags=re.I)
        core_tokens = []
        for tok in re.split(r'[_\s]+', stem):
            low = tok.casefold()
            if (low in {'body', 'face', 'hair', 'wing', 'eye', 'eyes', 'eyebrow', 'eyebrows',
                        'mouth', 'ui', 't', 'hairshadow', 'shadow', 'weapon', 'fx', 'halo', 'back', 'part', 'item'}
                    or re.fullmatch(r'(body|face|hair|wing|eye|eyebrow)\d*', low)):
                break
            core_tokens.append(tok)
        prefix = '_'.join(core_tokens).strip('_')
        role = _json_role(md)
        if prefix and role in {'body', 'face', 'hair'}:
            prefixes.setdefault(prefix.casefold(), set()).add(role)
    major = sorted(p for p, roles in prefixes.items() if len(roles) >= 2)
    if len(major) >= 2:
        return ['目录包含多套主要外观/角色前缀 (%s)，请核对映射行与候选JSON。' % ', '.join(major[:5])]
    return []


def _thumbnail(im, cache):
    """Blender image copy is scaled, never the user's image or color space."""
    if im is None:return None
    key = im.as_pointer()
    if key in cache:return cache[key]
    bpy = sys.modules.get('bpy')
    try:
        if not bpy or im.size[0] == 0:return None
        cp = im.copy()
        try:
            cp.scale(32,32)
            if np is not None and hasattr(cp.pixels, 'foreach_get'):
                n_px = int(cp.size[0]) * int(cp.size[1])
                buf = np.empty(n_px * 4, dtype=np.float32)
                cp.pixels.foreach_get(buf)
                result = (tuple(im.size), buf.reshape(n_px, 4)[:, :3].ravel().tolist())
            else:
                pixels = list(cp.pixels)
                result = (tuple(im.size),[pixels[i] for i in range(len(pixels)) if i%4 != 3])
        finally:bpy.data.images.remove(cp)
        cache[key] = result
        return result
    except (RuntimeError,ValueError,OSError):return None


def _static_image(image):
    # Current-frame pixels cannot prove a low-alpha layer stays low-alpha. Do not
    # admit movies, sequences, tiled/viewer images, or animated image datablocks.
    return (image is not None and getattr(image,'source',None) in {'FILE','GENERATED'}
            and not getattr(image,'animation_data',None))


def _alpha_range(image):
    """Read all static source alpha without scaling or altering the source image."""
    if not _static_image(image) or min(image.size) <= 0:
        return None
    try:
        pixels = image.pixels
        total = int(image.size[0]) * int(image.size[1]) * 4
        # A truncated buffer, alpha-less image, or out-of-range alpha is not
        # evidence for a genuinely low-alpha source. Do not sample a thumbnail.
        if len(pixels) != total:
            return None
        if int(getattr(image, 'channels', 4)) != 4:
            return None
        if np is not None and hasattr(pixels, 'foreach_get'):
            values = np.empty(total, dtype=np.float32)
            pixels.foreach_get(values)
            alpha = values[3::4]
            if not alpha.size or not np.isfinite(alpha).all():
                return None
            lo, hi = float(alpha.min()), float(alpha.max())
            if lo < 0. or hi > 1.:
                return None
            return [lo, hi]
        from array import array
        values = array('f', [0.]) * len(pixels)
        if hasattr(pixels, 'foreach_get'):
            pixels.foreach_get(values)
        else:
            values[:] = array('f', pixels)
        alpha = values[3::4]
        if not alpha or not all(math.isfinite(x) and 0. <= x <= 1. for x in alpha):
            return None
        return [float(min(alpha)), float(max(alpha))]
    except (RuntimeError, ValueError, TypeError):
        return None


def _distance(a,b):
    if not a or not b:return math.inf
    wa,ha=a[0];wb,hb=b[0]
    if abs(wa/ha-wb/hb)>.01:return math.inf
    return sum(abs(x-y) for x,y in zip(a[1],b[1]))/len(a[1])


def _json_role(md):
    # Token semantics only. Prefix character identity is never examined.
    token = _text(md.stem)
    if re.search(r'hair_?shadow', token):
        return 'hair_shadow'  # Separate effect pass, never the hair surface.
    role=classify_name(re.sub(r'^mat_','',md.stem,flags=re.I))
    # Props/effects (weapon, FX, halo, back, accessory part, items) are not the
    # character surface; they must not compete for body slots. Wings keep role.
    if role!='wing' and re.search(r'(^|_)(weapon\d*|fx\d*|halo|back|part|item)(_|$)',token):
        return 'prop'
    return role


def _state_score(md,mat,role):
    mmd=mat.mmd_material
    name=_text(mmd.name_j or mat.name)
    transparent = bool(re.search(r'(^|_)t(_|$)',_text(md.stem))) or float(md.get('_DstBlend',0) or 0)==10
    score=0.
    if role in {'eye','eye_highlight','eyebrow','mouth','eye_shadow','eye_shadow_texture'}:return score
    # Opaque native surface is not evidence for an alternate transparent pass.
    score += 0. if not transparent else .06
    if float(mmd.alpha)<.999:score += .04 if not transparent else 0.
    if any(x in name for x in ('透','透明','薄纱','sheer','transparent')):score += -.10 if transparent else .1
    ds=md.get('_DoubleSided')
    if ds is not None and bool(ds) != bool(mmd.is_double_sided):score+=.005
    return score


def _required(role):
    return {'_MainTex','_LightTex','_OtherDataTex','_OtherDataTex2'} if role in {'body','hair','wing'} else {'_MainTex','_LightTex'} if role=='face' else {'_MainTex'}


def _family(path, index):
    p=Path(path)
    if not re.search(r'_d$',p.stem,re.I):return {}
    result={'_MainTex':str(p)}
    for prop,suffix in (('_LightTex','N'),('_OtherDataTex','M'),('_OtherDataTex2','A')):
        ref=p.stem[:-1]+suffix
        try:target=index.find(ref)
        except (ValueError,OSError):target=None
        if target:result[prop]=target
    return result


def _face_can_use_math_sdf(md):
    """Face JSON has a non-null unnamed _LightTex reference absent from this character folder."""
    if md.textures.get('_LightTex'):
        return False
    unres = getattr(md, 'unresolved', {}).get('_LightTex')
    if not unres or unres.get('state') != 'missing':
        return False
    raw = unres.get('raw')
    return isinstance(raw, dict) and not raw.get('IsNull') and not str(raw.get('Name') or '').strip()


def _choices(row, entries, index):
    """User-selectable JSON identities for one slot (explicit choice, never a guess).

    A JSON whose texture references are missing is completed only for the missing
    required maps, from the slot's nearest atlas family; that is reported to the
    user as a choice, not recorded as binding evidence.
    """
    role=row['role'];target='eye' if role in {'eye_highlight','eye_shadow','eye_shadow_texture'} else 'face' if role=='mouth' else role
    fill_path=row.get('atlas_path') or next((c['path'] for c in row.get('atlas_candidates',[])),'')
    family=_family(fill_path,index) if fill_path else {}
    result=[]
    for md in entries:
        jr=_json_role(md)
        if jr=='hair_shadow':continue
        overrides={}
        merged=dict(md.textures)
        for prop in _required(role):
            if merged.get(prop):continue
            if family.get(prop):overrides[prop]=family[prop];merged[prop]=family[prop]
        builtin_face_sdf = ''
        math_face_sdf = False
        if role == 'face' and jr == 'face' and merged.get('_MainTex') and not merged.get('_LightTex'):
            matched_builtin = resources.match_builtin_face_sdf(md)
            if matched_builtin is not None:
                builtin_face_sdf, sdf_abs = matched_builtin
                overrides['_LightTex'] = sdf_abs
                merged['_LightTex'] = sdf_abs
            elif _face_can_use_math_sdf(md):
                math_face_sdf = True
            else:
                continue
        elif any(not merged.get(prop) for prop in _required(role)):
            continue
        if role in {'body','hair','wing'}:
            # 手动选 JSON 会整体替换贴图覆写：这里同样补上 PathID→本地/内置 MatCap 兜底，避免金属/丝袜槽丢失 MatCap。
            for prop in _MATCAP_PROPS:
                if merged.get(prop):continue
                matched=resources.match_builtin_matcap(md,prop,index)
                if matched is not None:
                    overrides[prop]=matched[1];merged[prop]=matched[1]
        item={'stem':md.stem,'texture_overrides':overrides,'same_role':jr==target}
        if builtin_face_sdf:
            item['builtin_face_sdf']=builtin_face_sdf
        if math_face_sdf:
            item['math_face_sdf']=True
        result.append(item)
    result.sort(key=lambda c:(not c['same_role'],c['stem']))
    return result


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
                        if not len(v.groups):
                            weights = ()
                        else:
                            weights = tuple(sorted((group_names[g.group], float(g.weight)) for g in v.groups))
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
    for identity,entry in families.items():
        covered=Counter()
        for geometry in entry[geometry_field].values():
            if not geometry['blockers']:covered.update(geometry['triangles'])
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


_MATCAP_PROPS = (
    '_MatCapTex', '_MatCapTex2', '_MatCapTex3', '_MatCapTex4', '_MatCapTex5',
)


def _apply_matcap_fallbacks(row, md, index):
    """Resolve unnamed _MatCapTex* slots via PathID->Name (local first, then bundled public MatCaps)."""
    if md is None or row.get('role') not in {'body', 'hair', 'wing'}:
        return
    overrides = dict(row.get('texture_overrides') or {})
    unres = dict(row.get('unresolved') or {})
    matched_any = False
    for prop in _MATCAP_PROPS:
        if md.textures.get(prop) or overrides.get(prop):
            continue
        matched = resources.match_builtin_matcap(md, prop, index)
        if matched is None:
            continue
        stem, resolved_path, origin = matched
        overrides[prop] = resolved_path
        unres.pop(prop, None)
        matched_any = True
        if origin == 'local_pathid':
            row['evidence'].append(f'{prop} 按 PathID 命中目录 MatCap ({stem})')
        else:
            row['evidence'].append(f'{prop} 自动匹配内置公共 MatCap ({stem})')
    if matched_any:
        row['texture_overrides'] = overrides
        row['unresolved'] = unres
        if md.get('_MatCap') != 0.0:
            row.setdefault('switches', {})['matcap'] = True


def plan(materials, meshes, arm, resource_dir='', *, mode='GAME_JSON') -> dict:
    if mode == 'PMX_STYLIZED':
        from . import pmx_classify
        return pmx_classify.plan_pmx(materials, meshes, arm)
    mats=list(materials);warnings=[];errors=[];slot_errors=[]
    result={'profile':None,'rows':[],'errors':errors,'slot_errors':slot_errors,'warnings':warnings,'resource_dir':'',
            'material_names':[m.mmd_material.name_j or m.name for m in mats],
            'original_bones':len(arm.data.bones),'catalog':[],'resource_hashes':{}}
    if not str(resource_dir or '').strip():
        errors.append('必须选择包含对应角色 JSON 与贴图的资源目录。');return result
    try:root=resources.normalize_root(resource_dir);catalog=resources.resolve_catalog(root)
    except (OSError,ValueError,TypeError,RuntimeError) as exc:
        errors.append('资源目录无法解析: '+str(exc));return result
    result['resource_dir']=root
    warnings.extend(catalog.get('warnings',[]))
    # Broken/unreferenced catalogue entries stay visible in diagnostics; selected
    # material bindings are checked below and cannot bypass required maps.
    warnings.extend('资源目录诊断: '+str(e) for e in catalog.get('errors',[]))
    entries=list(catalog['materials']);index=catalog['index']
    result['catalog']=[{'stem':m.stem,'path':str(m.path),'textures':dict(m.textures),
                        'resolution':getattr(m,'resolution',{}),'unresolved':getattr(m,'unresolved',{})} for m in entries]
    if not entries:errors.append('目录没有可解析的游戏材质 JSON。');return result
    bpy=sys.modules.get('bpy');cache={};loaded=[];thumbs={};binding_candidates={}
    # Candidate textures include nameless-reference structural families. Loading
    # them is read-only and temporary; no image ownership is assigned here.
    paths=set()
    for md in entries:
        ref=md.textures.get('_MainTex')
        if ref:
            try:p=index.find(ref)
            except (ValueError,OSError):p=None
            if p:paths.add(str(Path(p).resolve()))
    for p in Path(root).rglob('*'):
        if p.is_file() and p.suffix.lower() in {'.png','.tga','.dds','.bmp','.jpg','.jpeg'} and re.search(r'_d$',p.stem,re.I):paths.add(str(p.resolve()))
    warnings.extend(_appearance_prefix_warnings(entries))
    size_buckets = _build_size_hash_index(paths)
    hash_cache = {}
    thumbs_ready = [False]
    def _ensure_thumbs():
        if thumbs_ready[0]:
            return
        thumbs_ready[0] = True
        for path in sorted(paths):
            try:
                im=bpy.data.images.load(path,check_existing=False);loaded.append(im);thumbs[path]=_thumbnail(im,cache)
            except (RuntimeError,OSError):warnings.append('无法解码候选贴图: '+path)
    try:
        for slot,mat in enumerate(mats):
            name=result['material_names'][slot];role=classify_name(name);mmd=mat.mmd_material
            row={'slot':slot,'name':name,'stem':'','role':role,'role_evidence':'name-token' if _role_is_explicit(name,role) else 'default-unconstrained',
                 'state':'AUTO','alpha':float(mmd.alpha),
                 'transparency':'AUTO','transparent_auto':looks_transparent(name,role,mmd.alpha),
                 'sourceAlpha':float(mmd.alpha),'outline':0. if role in NO_EDGE else .30 if role=='face' else .34 if role=='hair' else .38,
                 'palette':None,'archive':False,'backend':'GAME_JSON','confidence':0.,'evidence':[],'warnings':[],
                 'texture_overrides':{},'preserve_source_texture':False,'keep_original':False,'choices':[],
                 'switches':{},'unresolved_states':{}}
            result['rows'].append(row)
            base_img = _base_image(mat)
            source_path = _image_path(base_img)
            sha_matches = _exact_sha256_matches(source_path, size_buckets, hash_cache)
            atlas=''
            source = None
            if len(sha_matches) == 1:
                atlas = sha_matches[0]
                row['atlas_candidates'] = [{'distance': 0.0, 'path': atlas}]
                row['evidence'].append('exact-sha256-atlas')
            else:
                if len(sha_matches) > 1:
                    row['warnings'].append('Tier-0 SHA256 命中多个字节相同贴图，严格不按文件名排序选择')
                _ensure_thumbs()
                source=_thumbnail(base_img,cache)
                candidates=sorted(((_distance(source,t),p) for p,t in thumbs.items()),key=lambda x:(x[0],x[1]))
                row['atlas_candidates']=[{'distance':d,'path':p} for d,p in candidates[:4] if math.isfinite(d)]
                if candidates and candidates[0][0]<=.06 and (len(candidates)==1 or candidates[1][0]-candidates[0][0]>.012):
                    atlas=candidates[0][1];row['evidence'].append('32px线性RGB图像关联 MAE=%.7f'%candidates[0][0])
                elif candidates and candidates[0][0]<=.25 and (len(candidates)==1 or (candidates[1][0]>candidates[0][0]+1e-6 and candidates[1][0]>=candidates[0][0]*1.4)) and source and source[0]==thumbs[candidates[0][1]][0]:
                    atlas=candidates[0][1];row['warnings'].append('图像关联为较低置信度，已记录');row['evidence'].append('loose-MAE=%.7f'%candidates[0][0])
            if role=='eye_shadow':
                # A solid black PMX overlay must not be replaced by a face-atlas
                # sample. Still use the selected game's Eye JSON parameters.
                if source is None:
                    source = _thumbnail(base_img, cache)
                if source is None or max(source[1])-min(source[1])<.015:
                    row['role']='eye_shadow';atlas=''
                else:row['role']=role='eye_shadow_texture'
            if role=='face' and not bool(mmd.enabled_toon_edge):
                row['role']=role='eyebrow';row['outline']=0.;row['evidence'].append('Face命名但无描边的小面片，按脸部贴花域处理')
            row['atlas_path']=atlas
            source_role=role
            target_role='eye' if role in {'eye_highlight','eye_shadow','eye_shadow_texture'} else 'face' if role=='mouth' else role
            compatible=[]
            # Freeze EVERY atlas-compatible catalog identity before state ranking
            # or specialized source-preserving inference. The latter must never
            # become evidence for automatic MME suppression.
            atlas_proven=bool(atlas)
            for md in entries:
                jr=_json_role(md)
                # A prop JSON (weapon/FX/...) may serve a body-domain slot only when
                # its own named _MainTex is the proven atlas; it never wins over a
                # character JSON (dropped below).
                if jr=='prop' and target_role=='body' and atlas:jr='body'
                if jr != target_role:continue
                ref=md.textures.get('_MainTex')
                try:main=str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
                except (ValueError,OSError):main=''
                overrides={}
                if atlas and main and main!=atlas:continue
                if atlas and not main:
                    # Only an actual non-null serialized reference can be resolved
                    # from independent PMX atlas evidence. A deliberately textureless
                    # material is not a missing-reference candidate.
                    if '_MainTex' not in getattr(md, 'references', {}):continue
                    overrides=_family(atlas,index) if role in {'body','hair','wing'} else {'_MainTex':atlas}
                if not atlas and source_role not in {'eye_shadow'}:continue
                merged={**md.textures,**overrides}
                builtin_face_sdf = ''
                math_face_sdf = False
                if role == 'face' and jr == 'face' and bool(merged.get('_MainTex')) and not merged.get('_LightTex'):
                    matched_builtin = resources.match_builtin_face_sdf(md)
                    if matched_builtin is not None:
                        builtin_face_sdf, sdf_abs = matched_builtin
                        overrides = {**overrides, '_LightTex': sdf_abs}
                        merged['_LightTex'] = sdf_abs
                    elif _face_can_use_math_sdf(md):
                        math_face_sdf = True
                    else:
                        continue
                elif any(not merged.get(prop) for prop in _required(role) if role!='eye_shadow'):
                    continue
                penalty = 0.02 if builtin_face_sdf else (0.05 if math_face_sdf else 0.0)
                compatible.append((_state_score(md,mat,role)+penalty,md,overrides,math_face_sdf,builtin_face_sdf))
            # Explicit evidence beats inference: with a proven atlas, a JSON that
            # names that atlas itself outranks JSONs whose empty _MainTex was only
            # filled from the atlas family (e.g. Weapon/FX/Back with null names).
            if len(compatible)>1:
                chars=[c for c in compatible if _json_role(c[1])!='prop']
                if chars:compatible=chars
            if atlas and len(compatible)>1:
                explicit=[c for c in compatible if not c[2]]
                if explicit and len(explicit)<len(compatible):compatible=explicit
            # A body/accessory section may share a hair-only data atlas. Reuse its
            # JSON data parameters but explicitly keep the body shader domain.
            # Hair sharing the body atlas (no Hair JSON in the character) takes the
            # same route: JSON data from the atlas owner, hair domain kept.
            # Face decals (brow/lash/eyelid) with a proven face atlas but no Eyebrow
            # JSON use the face JSON that owns that same atlas.
            if not compatible and atlas and role=='eyebrow':
                for md in entries:
                    if _json_role(md)!='face':continue
                    ref=md.textures.get('_MainTex')
                    try:main=str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
                    except (ValueError,OSError):continue
                    if main==atlas and (all(md.textures.get(p) for p in _required('face')) or resources.match_builtin_face_sdf(md) is not None or _face_can_use_math_sdf(md)):
                        compatible.append((_state_score(md,mat,role)+.12,md,{},False,''))
                if compatible:row['warnings'].append('贴花使用同atlas的Face JSON参数（无独立Eyebrow JSON）')
            if not compatible and atlas and role in {'body','hair'}:
                for md in entries:
                    if _json_role(md) not in {'body','hair','wing'}:continue
                    if any(not md.textures.get(prop) for prop in _required(role)):continue
                    ref=md.textures.get('_MainTex')
                    try:main=str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
                    except (ValueError,OSError):continue
                    if main==atlas:compatible.append((_state_score(md,mat,role)+.12,md,{},False,''))
                if compatible:row['warnings'].append('附件共用数据族：使用该atlas的JSON参数，保留身体域')
            if atlas_proven and role in {'body','hair','wing'}:
                binding_candidates[mat.as_pointer()]=[(s, md, ov) for s, md, ov, _, _ in compatible]
            # A unique specialized wing domain can identify its parameter set
            # even when a PMX author repainted the wing atlas. Never use the
            # nearest unrelated body/weapon atlas; preserve that source colour.
            # Multiple complete wing JSONs remain unresolved, irrespective of score.
            if not compatible and role=='wing' and (atlas or _thumbnail(base_img, cache) is not None):
                specialized=[md for md in entries if _json_role(md)=='wing'
                             and all(md.textures.get(prop) for prop in _required(role))]
                if len(specialized)==1:
                    compatible=[(_state_score(specialized[0],mat,role),specialized[0],{},False,'')]
                    row['preserve_source_texture']=True
                    row['warnings'].append('INFERRED：唯一翅膀语义JSON；源贴图经过编辑，保留原D/Alpha。非原游戏绑定证明。')
                    row['evidence'].append('unique specialized wing domain; no nearest-atlas substitution')
            compatible.sort(key=lambda x:(x[0],x[1].stem))
            if compatible and (len(compatible)==1 or compatible[1][0]-compatible[0][0]>.009):
                score,md,overrides,math_face_sdf,builtin_face_sdf=compatible[0]
                row.update(stem=md.stem,json_path=str(md.path),texture_overrides=overrides,confidence=.98 if atlas else .82)
                row['evidence'] += ['独立JSON身份 '+md.stem,'语义域 '+role,'源透明度/双面与JSON状态排序']
                if builtin_face_sdf:
                    row['builtin_face_sdf']=builtin_face_sdf
                    row['warnings'].append('资源目录缺少脸部光照图，已按 PathID/名称自动匹配内置公共 SDF：%s（可在材质映射中切换或自选本地 SDF）' % builtin_face_sdf)
                    row['evidence'].append('缺失共享 _LightTex：匹配内置公共 ' + builtin_face_sdf)
                elif overrides:
                    row['warnings'].append('无Name引用以源atlas证据推断同族DNMA；不是PathID原样还原')
                if math_face_sdf:
                    row['math_face_sdf']=True
                    row['warnings'].append('资源目录缺少脸部 SDF 光照图（_LightTex），已自动启用纯数学自适应 Face SDF 兜底（可在材质映射切换内置/自选 SDF）')
                    row['evidence'].append('缺失共享 _LightTex：启用自适应数学 Face SDF')
                row['resolution']=getattr(md,'resolution',{})
                row['unresolved']=dict(getattr(md,'unresolved',{}))
                row['switches']=resources.summarize_switches(md)
                row['unresolved_states']=dict(Counter(item.get('state','missing') for item in row['unresolved'].values()))
                if role=='eye_shadow':row['color_override']=[0.,0.,0.,1.]
            else:
                row['unresolved_reason']='无法唯一关联材质JSON/atlas/state'
        # Build lazily from the complete PRE-RANKING catalog binding space only
        # when unresolved slots or MME duplicate verification actually need it.
        unresolved_ptrs = {m.as_pointer() for r, m in zip(result['rows'], mats) if not r['stem']}
        has_unresolved = bool(unresolved_ptrs)
        donor_ptrs = ({m.as_pointer() for r, m in zip(result['rows'], mats)
                       if not r.get('preserve_source_texture') and m.as_pointer() in binding_candidates}
                      if has_unresolved else set())
        geom_ptrs = unresolved_ptrs | donor_ptrs
        bindings = _material_geometry(meshes, binding_only=True, only_pointers=geom_ptrs) if has_unresolved else {}
        geometry = None
        families = {}
        if has_unresolved:
            for source_row, source_mat in zip(result['rows'], mats):
                pointer = source_mat.as_pointer()
                if source_row.get('preserve_source_texture'): continue
                for _, md, overrides in binding_candidates.get(pointer, []):
                    identity = (*_json_identity(md, overrides), source_row['role'])
                    entry = families.setdefault(identity, {'md': md, 'overrides': dict(overrides), 'rows': [], 'binding': {}})
                    entry['rows'].append(source_row)
                    if pointer in bindings: entry['binding'][pointer] = bindings[pointer]
        duplicate_proofs = {}
        strict_eligible = None
        for row, mat in zip(result['rows'], mats):
            if row['stem']: continue
            pointer = mat.as_pointer(); own = bindings.get(pointer)
            eligible = {identity: entry for identity, entry in families.items()
                        if row['role_evidence'] == 'default-unconstrained' or identity[2] == row['role']}
            matches = _duplicate_families(own, eligible, geometry_field='binding')
            matches = _prefer_base_variant(matches)
            diagnostic = {'schema': 'exact-source-position-uv-binding.v1', 'role_evidence': row['role_evidence'],
                'pre_ranking_families': len(eligible), 'candidate_families': [
                {'json_path': identity[0], 'stem': entry['md'].stem, 'role': identity[2],
                 'donor_slots': sorted({r['slot'] for r in entry['rows']})} for identity, entry in matches],
                'blockers': list(own['blockers']) if own else ['no source triangle evidence']}
            row['binding_evidence'] = diagnostic
            if len(matches) == 1:
                identity, entry = matches[0]; md = entry['md']
                # Scores may select just one of several catalog bindings. Require
                # actual selected donors for this exact path + overrides, not
                # hypothetical/unresolved donors or inferred overlay chains.
                donors = [r for r in entry['rows'] if r.get('json_path') == identity[0]
                          and tuple(sorted(r['texture_overrides'].items())) == identity[1]
                          and not r.get('preserve_source_texture')]
                selected = {m.as_pointer(): bindings[m.as_pointer()] for r, m in zip(result['rows'], mats)
                            if r in donors and m.as_pointer() in bindings and m != mat}
                if _duplicate_families(own, {identity: {'geometry': selected}}):
                    role = identity[2]
                    row.update(stem=md.stem, json_path=str(md.path), texture_overrides=dict(entry['overrides']),
                               preserve_source_texture=True, confidence=.90, role=role,
                               resolution=getattr(md, 'resolution', {}), unresolved=dict(getattr(md, 'unresolved', {})),
                               switches=resources.summarize_switches(md))
                    row['unresolved_states']=dict(Counter(item.get('state', 'missing') for item in row['unresolved'].values()))
                    diagnostic.update(triangles=sum(own['triangles'].values()), unmatched_triangles=0)
                    row['evidence'].append('100%精确同绕序源位置/全部UV三角多重集被全局唯一JSON/语义族覆盖；仅数据绑定，不证明动画重复')
                    row['warnings'].append('借用底层JSON数据参数；保留源D/Alpha及可见性，不证明权重/动画重复或原MME效果等价')
                    row.pop('unresolved_reason', None)
                    if geometry is None:
                        strict_ptrs = unresolved_ptrs | {p for ent in families.values() for p in ent['binding']}
                        geometry = _material_geometry(meshes, only_pointers=strict_ptrs)
                        strict_eligible = {ident: {'geometry': {p: geometry[p] for p in ent['binding'] if p in geometry}}
                                           for ident, ent in families.items()}
                    strict_own = geometry.get(pointer)
                    cur_strict_eligible = {ident: strict_eligible[ident] for ident in eligible}
                    strict_matches = _duplicate_families(strict_own, cur_strict_eligible)
                    strict_selected = {p: geometry[p] for p in selected if p in geometry}
                    complete = _duplicate_families(strict_own, {identity: {'geometry': strict_selected}})
                    covered = Counter()
                    for g in strict_selected.values():
                        if not g['blockers']: covered.update(g['triangles'])
                    duplicate = {'schema': 'exact-oriented-corners.v1', 'pre_ranking_families': len(eligible),
                        'global_candidate_families': len(strict_matches),
                        'triangles': sum(strict_own['triangles'].values()) if strict_own else 0,
                        'unmatched_triangles': sum((strict_own['triangles'] - covered).values()) if strict_own else None,
                        'blockers': list(strict_own['blockers']) if strict_own else ['no exact geometry evidence']}
                    row['duplicate_evidence'] = duplicate
                    if len(strict_matches) == 1 and strict_matches[0][0] == identity and complete:
                        duplicate_proofs[pointer] = (identity, donors)
                    else: duplicate['blockers'].append('full weights/ShapeKeys/normal-space duplicate coverage or global uniqueness not proved')
                else: diagnostic['blockers'].append('no complete selected donor family')
            else:
                diagnostic['blockers'].append('global exact JSON family count is %d, not 1' % len(matches))
            if not row['stem']:
                # Never guessed: the slot keeps its native MMD material until the
                # user picks a JSON (row['choices']) or confirms keeping it.
                row['keep_original'] = True
                row['warnings'].append('精确数据绑定证据不足：默认保留MMD原材质（可在映射表手动选择JSON）；详见binding_evidence')
                message = '%02d %s: %s' % (row['slot'], row['name'], row.get('unresolved_reason', '无法关联'))
                errors.append(message); slot_errors.append(message)
        alpha_cache = {}
        for row, mat in zip(result['rows'], mats):
            if not row.get('preserve_source_texture') or not row.get('stem'): continue
            proof = duplicate_proofs.get(mat.as_pointer()); blockers = []
            if proof is None: blockers.append('no globally unique exact duplicate proof; specialized inference is not proof')
            blockers.extend(_mme_morph_blockers(arm, mat))
            raster_evidence = []
            if proof:
                identity = proof[0]
                md = next((m for m in entries if _json_identity(m, row['texture_overrides'])[0] == identity[0]), None)
                detached = resources.preview_backface_culling(md, row['role']) if md is not None else None
                effect_cull = resources.native_preview_culling(mat, detached, preserve_source_texture=True)
                for donor_row, donor_mat in zip(result['rows'], mats):
                    if donor_row in proof[1]:
                        blockers.extend('donor slot %d: %s' % (donor_row['slot'], reason)
                                        for reason in _mme_morph_blockers(arm, donor_mat))
                        donor_sides = getattr(donor_mat.mmd_material, 'is_double_sided', None)
                        effect_sides = getattr(mat.mmd_material, 'is_double_sided', None)
                        if donor_sides is None or effect_sides is None or bool(donor_sides) != bool(effect_sides):
                            blockers.append('donor/effect double-sided coverage differs or is unavailable')
                        donor_cull = resources.native_preview_culling(donor_mat, detached, preserve_source_texture=False) if detached is not None else None
                        raster_evidence.append({'donor_slot': donor_row['slot'], 'donor_backface_culling': donor_cull,
                                                'effect_backface_culling': effect_cull})
                        if donor_cull is None or effect_cull is None or donor_cull != effect_cull:
                            blockers.append('final donor/effect raster culling differs or is unavailable')
            base_image = _base_image(mat)
            if not _static_image(base_image): blockers.append('base source is not a static FILE/GENERATED image')
            sphere_image = _mme_sphere_image(mat)
            base_ptr = base_image.as_pointer() if hasattr(base_image, 'as_pointer') else id(base_image)
            if base_ptr in alpha_cache:
                alpha = alpha_cache[base_ptr]
            else:
                alpha = alpha_cache[base_ptr] = _alpha_range(base_image)
            additive=str(getattr(mat.mmd_material,'sphere_texture_type',''))=='2'
            if not additive:blockers.append('source sphere mode is not ADD')
            if sphere_image is None:blockers.append('no readable static native sphere source')
            if alpha is None or alpha[1]>.35:blockers.append('complete source alpha is not proven within [0, .35]')
            if blockers:
                row['effect_diagnostic']={'policy':'PRESERVE','blockers':blockers}
                row['warnings'].append('未默认关闭：MME重复效果证明不足；保留分部。手动恢复也不等于原MME效果复现。')
                continue
            identity,donors=proof
            own=geometry[mat.as_pointer()]['triangles']
            row['effect_policy']='MME_DUPLICATE_OFF'
            row['effect_evidence']={'schema':'exact-oriented-corners.v1','source_alpha_range':alpha,
                                    'sphere_texture_type':'2','sphere_source_readable':True,
                                     'static_source_images':True,'donor_effect_sidedness_equal':True,
                                     'final_raster_culling_equal':True,'raster_coverage':raster_evidence,
                                    'triangle_overlap':1.,'triangles':sum(own.values()),'unmatched_triangles':0,
                                    'comparison':'exact same-object oriented corner multiset, all UV/weights/ShapeKeys',
                                    'global_candidate_families':1,'json_path':identity[0],
                                    'donor_slots':sorted({r['slot'] for r in donors}),
                                    'material_morph_control':False}
            row['archive']=True
            row['warnings'].append('精确重复、全局唯一JSON族、无独立材质Morph的低Alpha加算源层：本渲染器默认关闭并归组保留。不是删除、原发色修正或原MME效果等效认证。')
        entries_by_path = {str(Path(m.path).resolve()): m for m in entries}
        for row in result['rows']:
            md_resolved = entries_by_path.get(row.get('json_path') or '')
            if md_resolved is not None:
                _apply_matcap_fallbacks(row, md_resolved, index)
                row['unresolved_states'] = dict(Counter(item.get('state', 'missing') for item in row.get('unresolved', {}).values()))
        for row in result['rows']:row['choices']=_choices(row,entries,index)
        math_face_ptrs={mat.as_pointer() for row,mat in zip(result['rows'],mats) if row.get('math_face_sdf')}
        if math_face_ptrs and meshes:
            try:
                from . import pmx_classify
                result['face_uv_anchor']=pmx_classify.detect_face_uv_anchor(meshes,math_face_ptrs)
            except Exception:
                result['face_uv_anchor']=None
        result['summary']={'materials':len(mats),'mapped':sum(bool(r['stem']) for r in result['rows']),
                           'unresolved':sum(not r['stem'] for r in result['rows'])}
    finally:
        for im in loaded:
            if bpy.data.images.get(im.name)==im:bpy.data.images.remove(im)
    return result
