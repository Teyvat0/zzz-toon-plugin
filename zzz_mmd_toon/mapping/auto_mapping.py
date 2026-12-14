# SPDX-License-Identifier: GPL-3.0-or-later
"""跨角色通用的游戏材质自动关联引擎。

由指定的 JSON/贴图目录提供游戏材质参数。图像相似度仅用于识别所属图集，
从不直接决定材质身份；每个 PMX 材质均按语义域与渲染状态独立解析，无角色白名单。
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
from ..core.constants import is_additive_overlay
from .pmx_classify import classify_slot_name, is_lip_surface
from . import texture_fingerprint

try:
    import numpy as np
except ImportError:
    np = None

ROLES = {'body','face','hair','wing','stocking','weapon','fx','eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}
NO_EDGE = {'eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth','fx'}


def outline_for_role(role):
    """默认描边宽度（帧比例）；角色改写后必须一起复核，不能沿用一个域的值。"""
    if role in NO_EDGE:
        return 0.
    return (.24 if role == 'weapon' else .26 if role == 'stocking' else .30 if role == 'face'
            else .34 if role == 'hair' else .38)


FACE_ROLES = {'face','eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}


def _text(value):
    return unicodedata.normalize('NFKC',str(value or '')).casefold()


def classify_name(name):
    """游戏 JSON 路径的材质语义域：与纯 PMX 路径共用 pmx_classify.classify_slot_name（B2）。

    唇部保留贴花域并复用 Face 图集。其余历史表情映射沿用 face。
    """
    role = classify_slot_name(name)
    return 'face' if role == 'face_decal' and not is_lip_surface(name) else role


def looks_transparent(name, role, pmx_alpha=1.):
    """Glass/sheer evidence for a body slot: material name token or PMX alpha < 1.

    Only a hint (the row stays user-overridable): hair/eyes/face keep their own alpha rules.
    """
    if role == 'fx':return True
    if role not in {'body','wing','stocking','weapon'}:return False
    t = _text(name)
    if any(x in t for x in ('镜片','鏡片','眼镜片','玻璃','透明','薄纱','レンズ','ガラス','lens','glass','sheer','transparent')):
        return True
    return float(pmx_alpha) < .999


def _role_is_explicit(name, role):
    # classify_name's catch-all body is NOT independent semantic evidence. A
    # nameless/general overlay must compete across all proven donor domains.
    return role!='body' or bool(re.search(r'body|torso|cloth|skin|身体|身體|躯|軀|肌|衣|服|肉|皮肤|皮膚|^体[0-9]*$',_text(name)))



from .common import (
    _base_image, _image_path, _file_size, _file_sha256,
    _build_size_hash_index, _exact_sha256_matches,
    _thumbnail, _static_image, _alpha_range, _distance,
    detect_face_uv_anchor, slot_uv_alpha_stats,
)
from .overlay_proof import (
    _exact_vector, _normal_corners, _material_geometry,
    _json_identity, _duplicate_families, _prefer_base_variant,
    _mme_morph_blockers, _mme_sphere_image,
)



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





def _json_role(md):
    # Token semantics only. Prefix character identity is never examined.
    token = _text(md.stem)
    if re.search(r'hair_?shadow', token):
        return 'hair_shadow'  # Separate effect pass, never the hair surface.
    if re.search(r'(^|_)(fx\d*|vfx\d*|efx\d*|effect\d*|particle\d*)(_|$)',token):
        return 'fx'
    if re.search(r'(^|_)(weapon\d*|wpn\d*|sword|blade|gun|bow|staff|shield)(_|$)',token):
        return 'weapon'
    if re.search(r'(^|_)(stocking\d*|socks?\d*|tights?\d*)(_|$)',token):
        return 'stocking'
    role=classify_name(re.sub(r'^mat_','',md.stem,flags=re.I))
    # Remaining accessory props (halo, back, part, item) stay as prop fallback.
    if role!='wing' and re.search(r'(^|_)(halo|back|part|item)(_|$)',token):
        return 'prop'
    return role


def _state_score(md,mat,role):
    mmd=mat.mmd_material
    name=_text(mmd.name_j or mat.name)
    transparent = bool(re.search(r'(^|_)t(_|$)',_text(md.stem))) or float(md.get('_DstBlend',0) or 0)==10
    score=0.
    if role in {'eye','eye_highlight','eyebrow','mouth','face_decal','eye_shadow','eye_shadow_texture','fx'}:return score
    # Opaque native surface is not evidence for an alternate transparent pass.
    score += 0. if not transparent else .06
    if float(mmd.alpha)<.999:score += .04 if not transparent else 0.
    if any(x in name for x in ('透','透明','薄纱','sheer','transparent')):score += -.10 if transparent else .1
    ds=md.get('_DoubleSided')
    if ds is not None and bool(ds) != bool(mmd.is_double_sided):score+=.005
    return score


def _required(role, md=None):
    if role in {'body','hair','wing','stocking'}:
        return {'_MainTex','_LightTex','_OtherDataTex','_OtherDataTex2'}
    if role == 'weapon':
        if md is not None:
            has_dnma = any(k in md.textures or k in getattr(md, 'references', {}) for k in ('_LightTex','_OtherDataTex','_OtherDataTex2'))
            if not has_dnma:
                return {'_MainTex'}
        return {'_MainTex','_LightTex','_OtherDataTex','_OtherDataTex2'}
    if role == 'face':
        return {'_MainTex','_LightTex'}
    return {'_MainTex'}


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
    role=row['role'];target='eye' if role in {'eye_highlight','eye_shadow','eye_shadow_texture'} else 'face' if role in {'mouth','face_decal'} else role
    fill_path=row.get('atlas_path') or next((c['path'] for c in row.get('atlas_candidates',[])),'')
    family=_family(fill_path,index) if fill_path else {}
    result=[]
    for md in entries:
        jr=_json_role(md)
        if jr=='hair_shadow':continue
        overrides={}
        merged=dict(md.textures)
        for prop in _required(role, md):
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
        elif any(not merged.get(prop) for prop in _required(role, md)):
            continue
        if role in {'body','hair','wing','stocking','weapon'}:
            # 手动选 JSON 会整体替换贴图覆写：这里同样补上 PathID→本地/内置 MatCap 兜底，避免金属/丝袜槽丢失 MatCap。
            for prop in _MATCAP_PROPS:
                if merged.get(prop):continue
                matched=resources.match_builtin_matcap(md,prop,index)
                if matched is not None:
                    overrides[prop]=matched[1];merged[prop]=matched[1]
        same_role = (jr == target) or (target in {'stocking', 'weapon'} and jr == 'body')
        item={'stem':md.stem,'texture_overrides':overrides,'same_role':same_role}
        if builtin_face_sdf:
            item['builtin_face_sdf']=builtin_face_sdf
        if math_face_sdf:
            item['math_face_sdf']=True
        result.append(item)
    result.sort(key=lambda c:(not c['same_role'],c['stem']))
    return result





_MATCAP_PROPS = (
    '_MatCapTex', '_MatCapTex2', '_MatCapTex3', '_MatCapTex4', '_MatCapTex5',
)


def _apply_matcap_fallbacks(row, md, index):
    """Resolve unnamed _MatCapTex* slots via PathID->Name (local first, then bundled public MatCaps)."""
    if md is None or row.get('role') not in {'body', 'hair', 'wing', 'stocking', 'weapon'}:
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


def _inherit_additive_overlay(rows):
    """A '+'-suffixed MMD pass shares its base material's JSON identity.

    Rips mark additive overlay passes with a trailing '+' (髮+, 袜-金属+). When the
    base slot resolved and the overlay did not, inherit the base binding instead of
    leaving the slot unmapped: the pass still renders through Additive Mode and keeps
    its source D/Alpha. Evidence is the naming convention plus the same role, not a
    geometry proof, so the row records that limit explicitly.
    """
    resolved = {}
    for row in rows:
        name = str(row.get('name') or '').strip()
        if row.get('stem') and name:
            resolved.setdefault(name, row)
    for row in rows:
        if row.get('stem'):
            continue
        name = str(row.get('name') or '').strip()
        if not is_additive_overlay(name):
            continue
        donor = resolved.get(name[:-1].strip())
        if donor is None or donor.get('role') != row.get('role'):
            continue
        for key in ('stem', 'json_path', 'backend', 'resolution', 'unresolved', 'switches', 'confidence'):
            if key in donor:
                row[key] = donor[key]
        row['texture_overrides'] = dict(donor.get('texture_overrides') or {})
        row['preserve_source_texture'] = True
        row['keep_original'] = False   # the overlay now has a binding; it is no longer an unmapped slot
        row.pop('additive_unproven', None)
        unresolved = row.get('unresolved') or {}
        row['unresolved_states'] = dict(Counter(item.get('state', 'missing') for item in unresolved.values()))
        row.pop('unresolved_reason', None)
        row.setdefault('evidence', []).append(
            '加法叠层（+）按同名底槽继承 JSON 身份：名称约定 + 同对象同角色；保留源 D/Alpha')
        row.setdefault('warnings', []).append(
            '该 + 叠层未做独立几何多重集证明；绑定来自同角色底槽的同名继承，渲染走 Additive Mode')
        row['binding_evidence'] = {'schema': 'additive-overlay-name-inheritance.v1',
                                   'donor_slot': donor.get('slot'), 'donor_stem': donor.get('stem')}
    return rows


def _slot_uvs(meshes, mat):
    """Active-UV corners of every polygon using ``mat`` (numpy Nx2), or None."""
    if np is None or mat is None:
        return None
    ptr = mat.as_pointer(); chunks = []
    for ob in meshes:
        me = ob.data
        idx = [i for i, m in enumerate(me.materials) if m is not None and m.as_pointer() == ptr]
        if not idx or me.uv_layers.active is None:
            continue
        n_poly, n_loop = len(me.polygons), len(me.loops)
        mi = np.empty(n_poly, dtype=np.int32); me.polygons.foreach_get('material_index', mi)
        start = np.empty(n_poly, dtype=np.int32); me.polygons.foreach_get('loop_start', start)
        total = np.empty(n_poly, dtype=np.int32); me.polygons.foreach_get('loop_total', total)
        if int(total.sum()) != n_loop:
            return None
        order = np.argsort(start, kind='stable')
        mask = np.repeat(np.isin(mi, idx)[order], total[order])
        uv = np.empty(n_loop * 2, dtype=np.float32); me.uv_layers.active.data.foreach_get('uv', uv)
        chunks.append(uv.reshape(n_loop, 2)[mask])
    return np.concatenate(chunks) if chunks else None


def _uv_sample(pixels, uv):
    """Nearest-texel RGB at UV corners with REPEAT wrapping; pixels is (h, w, 4)."""
    h, w = pixels.shape[:2]
    x = np.clip((np.mod(uv[:, 0], 1.0) * (w - 1)).astype(np.int64), 0, w - 1)
    y = np.clip((np.mod(uv[:, 1], 1.0) * (h - 1)).astype(np.int64), 0, h - 1)
    return pixels[y, x, :3]


EMPTY_ATLAS_BLACK = .02          # per-texel max channel below this counts as unpainted
EMPTY_ATLAS_MIN_FRACTION = .95   # share of slot corners that must be unpainted in the atlas
EMPTY_ATLAS_SOURCE_MEAN = .05    # the PMX source must actually carry paint there


def _atlas_region_empty(atlas_rgb, source_rgb):
    """Evidence that the matched game atlas is blank where this slot's UVs land while the
    PMX source texture is painted (the author repainted a region the game leaves black)."""
    if atlas_rgb is None or source_rgb is None or len(atlas_rgb) < 16 or len(atlas_rgb) != len(source_rgb):
        return None
    black = float((atlas_rgb.max(axis=1) < EMPTY_ATLAS_BLACK).mean())
    source_mean = float(source_rgb.mean())
    source_black = float((source_rgb.max(axis=1) < EMPTY_ATLAS_BLACK).mean())
    return {'schema': 'empty-atlas-uv-region.v1', 'corners': int(len(atlas_rgb)),
            'atlas_black_fraction': round(black, 4), 'source_mean': round(source_mean, 4),
            'source_black_fraction': round(source_black, 4),
            'empty': black >= EMPTY_ATLAS_MIN_FRACTION and source_mean >= EMPTY_ATLAS_SOURCE_MEAN and source_black < .5}


def _image_rgba(im, cache):
    if im is None or np is None:
        return None
    key = im.as_pointer()
    if key not in cache:
        try:
            w, h = int(im.size[0]), int(im.size[1])
            buf = np.empty(w * h * 4, dtype=np.float32); im.pixels.foreach_get(buf)
            cache[key] = buf.reshape(h, w, 4)
        except (RuntimeError, ValueError, AttributeError, TypeError):
            cache[key] = None
    return cache[key]


def _additive_overlay(name):
    """MMD rips duplicate an additive pass under a trailing "+" (e.g. 髮+)."""
    return is_additive_overlay(name)


def _match_slot_atlas(mat, role, row, *, size_buckets, hash_cache, ensure_thumbs,
                      thumbs, cache, loaded_by_path, pixel_cache, meshes):
    """为单个 PMX 材质槽匹配最可信的游戏图集（Tier-0 SHA256 -> 32px 线性 RGB）。"""
    mmd = mat.mmd_material
    base_img = _base_image(mat)
    source_path = _image_path(base_img)
    sha_matches = _exact_sha256_matches(source_path, size_buckets, hash_cache)
    atlas = ''
    source = None
    if len(sha_matches) == 1:
        atlas = sha_matches[0]
        row['atlas_candidates'] = [{'distance': 0.0, 'path': atlas}]
        row['evidence'].append('exact-sha256-atlas')
    else:
        if len(sha_matches) > 1:
            row['warnings'].append('Tier-0 SHA256 命中多个字节相同贴图，严格不按文件名排序选择')
        ensure_thumbs()
        source = _thumbnail(base_img, cache)
        candidates = sorted(((_distance(source, t), p) for p, t in thumbs.items()), key=lambda x: (x[0], x[1]))
        row['atlas_candidates'] = [{'distance': d, 'path': p} for d, p in candidates[:4] if math.isfinite(d)]
        if candidates and candidates[0][0] <= .06 and (len(candidates) == 1 or candidates[1][0] - candidates[0][0] > .012):
            atlas = candidates[0][1]
            row['evidence'].append('32px线性RGB图像关联 MAE=%.7f' % candidates[0][0])
        elif (
            candidates
            and candidates[0][0] <= .25
            and (len(candidates) == 1 or (candidates[1][0] > candidates[0][0] + 1e-6 and candidates[1][0] >= candidates[0][0] * 1.4))
            and source
            and source[0] == thumbs[candidates[0][1]][0]
        ):
            atlas = candidates[0][1]
            row['warnings'].append('图像关联为较低置信度，已记录')
            row['evidence'].append('loose-MAE=%.7f' % candidates[0][0])

    if role == 'eye_shadow':
        # 纯黑目影叠层不能被脸部图集覆盖，保留 eye_shadow 域并借用 Eye JSON 参数
        if source is None:
            source = _thumbnail(base_img, cache)
        if source is None or max(source[1]) - min(source[1]) < .015:
            row['role'] = 'eye_shadow'
            atlas = ''
        else:
            row['role'] = role = 'eye_shadow_texture'
    if role == 'face' and not bool(mmd.enabled_toon_edge):
        row['role'] = role = 'eyebrow'
        row['outline'] = 0.
        row['evidence'].append('Face命名但无描边的小面片，按脸部贴花域处理')

    row['atlas_path'] = atlas
    if role == 'stocking' and atlas and atlas in loaded_by_path:
        # 图像相似度只证明所属图集，若该槽 UV 落在图集空白区则保留 PMX 自绘底色
        uv = _slot_uvs(meshes, mat)
        atlas_px = _image_rgba(loaded_by_path[atlas], pixel_cache)
        source_px = _image_rgba(base_img, pixel_cache)
        region = (
            _atlas_region_empty(_uv_sample(atlas_px, uv), _uv_sample(source_px, uv))
            if uv is not None and atlas_px is not None and source_px is not None
            else None
        )
        if region is not None:
            row['atlas_region'] = region
            if region['empty']:
                row['preserve_source_texture'] = True
                row['evidence'].append('游戏图集在该槽UV区域为空(%.0f%%纯黑)；保留PMX源贴图作为底色' % (region['atlas_black_fraction'] * 100))
                row['warnings'].append('源贴图在图集空白区有作者自绘内容：底色取PMX源D，其余数据通道仍用游戏JSON')
    return role, atlas, base_img


def _find_compatible_jsons(mat, role, atlas, entries, index, row, cache, base_img, binding_candidates):
    """按语义域、图集证明、内置/数学 SDF 兜底与共用数据族规则筛选候选游戏 JSON。"""
    source_role = role
    target_role = 'eye' if role in {'eye_highlight', 'eye_shadow', 'eye_shadow_texture'} else 'face' if role in {'mouth', 'face_decal'} else role
    compatible = []
    atlas_proven = bool(atlas)

    for md in entries:
        jr = _json_role(md)
        if jr == 'prop' and target_role in {'body', 'stocking', 'weapon', 'fx'} and atlas:
            jr = target_role
        if target_role == 'stocking':
            if jr not in {'stocking', 'body'}:
                continue
        elif jr != target_role:
            continue
        ref = md.textures.get('_MainTex')
        try:
            main = str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
        except (ValueError, OSError):
            main = ''
        overrides = {}
        if atlas and main and main != atlas:
            continue
        if atlas and not main:
            if '_MainTex' not in getattr(md, 'references', {}):
                continue
            overrides = _family(atlas, index) if role in {'body', 'hair', 'wing', 'stocking', 'weapon'} else {'_MainTex': atlas}
        if not atlas and source_role not in {'eye_shadow'}:
            continue
        merged = {**md.textures, **overrides}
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
        elif any(not merged.get(prop) for prop in _required(role, md) if role != 'eye_shadow'):
            continue
        penalty = 0.02 if builtin_face_sdf else (0.05 if math_face_sdf else 0.0)
        compatible.append((_state_score(md, mat, role) + penalty, md, overrides, math_face_sdf, builtin_face_sdf))

    if len(compatible) > 1:
        chars = [c for c in compatible if _json_role(c[1]) != 'prop']
        if chars:
            compatible = chars
    if atlas and len(compatible) > 1:
        explicit = [c for c in compatible if not c[2]]
        if explicit and len(explicit) < len(compatible):
            compatible = explicit

    # 共用图集回退：脸部贴花借用同图集 Face JSON；身体/头发/武器附件借用同图集数据族
    if not compatible and atlas and role == 'eyebrow':
        for md in entries:
            if _json_role(md) != 'face':
                continue
            ref = md.textures.get('_MainTex')
            try:
                main = str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
            except (ValueError, OSError):
                continue
            if main == atlas and (all(md.textures.get(p) for p in _required('face')) or resources.match_builtin_face_sdf(md) is not None or _face_can_use_math_sdf(md)):
                compatible.append((_state_score(md, mat, role) + .12, md, {}, False, ''))
        if compatible:
            row['warnings'].append('贴花使用同atlas的Face JSON参数（无独立Eyebrow JSON）')
    if not compatible and atlas and role in {'body', 'hair', 'weapon'}:
        for md in entries:
            if _json_role(md) not in {'body', 'hair', 'wing'}:
                continue
            if any(not md.textures.get(prop) for prop in _required(role, md)):
                continue
            ref = md.textures.get('_MainTex')
            try:
                main = str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
            except (ValueError, OSError):
                continue
            if main == atlas:
                compatible.append((_state_score(md, mat, role) + .12, md, {}, False, ''))
        if compatible:
            row['warnings'].append('附件共用数据族：使用该atlas的JSON参数，保留身体域')

    # 在状态排序与特化推断之前冻结所有经图集证明的候选身份，供几何重复证明使用
    if atlas_proven and role in {'body', 'hair', 'wing'}:
        binding_candidates[mat.as_pointer()] = [(s, md, ov) for s, md, ov, _, _ in compatible]

    if not compatible and role == 'wing' and (atlas or _thumbnail(base_img, cache) is not None):
        specialized = [md for md in entries if _json_role(md) == 'wing'
                       and all(md.textures.get(prop) for prop in _required(role))]
        if len(specialized) == 1:
            compatible = [(_state_score(specialized[0], mat, role), specialized[0], {}, False, '')]
            row['preserve_source_texture'] = True
            row['warnings'].append('INFERRED：唯一翅膀语义JSON；源贴图经过编辑，保留原D/Alpha。非原游戏绑定证明。')
            row['evidence'].append('unique specialized wing domain; no nearest-atlas substitution')

    compatible.sort(key=lambda x: (x[0], x[1].stem))
    if compatible and (len(compatible) == 1 or compatible[1][0] - compatible[0][0] > .009):
        score, md, overrides, math_face_sdf, builtin_face_sdf = compatible[0]
        row.update(stem=md.stem, json_path=str(md.path), texture_overrides=overrides, confidence=.98 if atlas else .82)
        row['evidence'] += ['独立JSON身份 ' + md.stem, '语义域 ' + role, '源透明度/双面与JSON状态排序']
        if builtin_face_sdf:
            row['builtin_face_sdf'] = builtin_face_sdf
            row['warnings'].append('资源目录缺少脸部光照图，已按 PathID/名称自动匹配内置公共 SDF：%s（可在材质映射中切换或自选本地 SDF）' % builtin_face_sdf)
            row['evidence'].append('缺失共享 _LightTex：匹配内置公共 ' + builtin_face_sdf)
        elif overrides:
            row['warnings'].append('无Name引用以源atlas证据推断同族DNMA；不是PathID原样还原')
        if math_face_sdf:
            row['math_face_sdf'] = True
            row['warnings'].append('资源目录缺少脸部 SDF 光照图（_LightTex），已自动启用纯数学自适应 Face SDF 兜底（可在材质映射切换内置/自选 SDF）')
            row['evidence'].append('缺失共享 _LightTex：启用自适应数学 Face SDF')
        row['resolution'] = getattr(md, 'resolution', {})
        row['unresolved'] = dict(getattr(md, 'unresolved', {}))
        row['switches'] = resources.summarize_switches(md)
        row['unresolved_states'] = dict(Counter(item.get('state', 'missing') for item in row['unresolved'].values()))
        if role == 'eye_shadow':
            row['color_override'] = [0., 0., 0., 1.]
    else:
        row['unresolved_reason'] = '无法唯一关联材质JSON/atlas/state'


def _resolve_unresolved_by_geometry(rows, mats, meshes, binding_candidates, additive_overlays, errors, slot_errors):
    """对未匹配槽按精确源位置+全部UV三角多重集匹配唯一 JSON 族，并收集严格重复证明。"""
    unresolved_ptrs = {m.as_pointer() for r, m in zip(rows, mats)
                       if not r['stem'] and not _additive_overlay(r.get('name'))}
    has_unresolved = bool(unresolved_ptrs)
    donor_ptrs = ({m.as_pointer() for r, m in zip(rows, mats)
                   if not r.get('preserve_source_texture') and m.as_pointer() in binding_candidates}
                  if has_unresolved else set())
    bindings = _material_geometry(meshes, binding_only=True, only_pointers=unresolved_ptrs | donor_ptrs) if has_unresolved else {}
    geometry = None
    families = {}
    if has_unresolved:
        for source_row, source_mat in zip(rows, mats):
            pointer = source_mat.as_pointer()
            if source_row.get('preserve_source_texture'):
                continue
            for _, md, overrides in binding_candidates.get(pointer, []):
                identity = (*_json_identity(md, overrides), source_row['role'])
                entry = families.setdefault(identity, {'md': md, 'overrides': dict(overrides), 'rows': [], 'binding': {}})
                entry['rows'].append(source_row)
                if pointer in bindings:
                    entry['binding'][pointer] = bindings[pointer]

    duplicate_proofs = {}
    strict_eligible = None
    for row, mat in zip(rows, mats):
        if row['stem']:
            continue
        if _additive_overlay(row.get('name')):
            row['keep_original'] = True
            row['additive_unproven'] = True
            row['warnings'].append('加法叠层（材质名以 + 结尾）：未证明是重复层，默认渲染；可在“高级与回退”一键关闭')
            additive_overlays.append({'slot': row['slot'], 'name': row['name'], 'action': 'rendered_unproven'})
            continue
        pointer = mat.as_pointer()
        own = bindings.get(pointer)
        eligible = {identity: entry for identity, entry in families.items()
                    if row['role_evidence'] == 'default-unconstrained' or identity[2] == row['role']}
        matches = _prefer_base_variant(_duplicate_families(own, eligible, geometry_field='binding'))
        diagnostic = {
            'schema': 'exact-source-position-uv-binding.v1',
            'role_evidence': row['role_evidence'],
            'pre_ranking_families': len(eligible),
            'candidate_families': [
                {'json_path': identity[0], 'stem': entry['md'].stem, 'role': identity[2],
                 'donor_slots': sorted({r['slot'] for r in entry['rows']})}
                for identity, entry in matches
            ],
            'blockers': list(own['blockers']) if own else ['no source triangle evidence'],
        }
        row['binding_evidence'] = diagnostic
        if len(matches) == 1:
            identity, entry = matches[0]
            md = entry['md']
            donors = [r for r in entry['rows'] if r.get('json_path') == identity[0]
                      and tuple(sorted(r['texture_overrides'].items())) == identity[1]
                      and not r.get('preserve_source_texture')]
            selected = {m.as_pointer(): bindings[m.as_pointer()] for r, m in zip(rows, mats)
                        if r in donors and m.as_pointer() in bindings and m != mat}
            if _duplicate_families(own, {identity: {'geometry': selected}}):
                role = identity[2]
                row.update(
                    stem=md.stem, json_path=str(md.path), texture_overrides=dict(entry['overrides']),
                    preserve_source_texture=True, confidence=.90, role=role,
                    resolution=getattr(md, 'resolution', {}), unresolved=dict(getattr(md, 'unresolved', {})),
                    switches=resources.summarize_switches(md),
                )
                row['unresolved_states'] = dict(Counter(item.get('state', 'missing') for item in row['unresolved'].values()))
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
                    if not g['blockers']:
                        covered.update(g['triangles'])
                duplicate = {
                    'schema': 'exact-oriented-corners.v1',
                    'pre_ranking_families': len(eligible),
                    'global_candidate_families': len(strict_matches),
                    'triangles': sum(strict_own['triangles'].values()) if strict_own else 0,
                    'unmatched_triangles': sum((strict_own['triangles'] - covered).values()) if strict_own else None,
                    'blockers': list(strict_own['blockers']) if strict_own else ['no exact geometry evidence'],
                }
                row['duplicate_evidence'] = duplicate
                if len(strict_matches) == 1 and strict_matches[0][0] == identity and complete:
                    duplicate_proofs[pointer] = (identity, donors)
                else:
                    duplicate['blockers'].append('full weights/ShapeKeys/normal-space duplicate coverage or global uniqueness not proved')
            else:
                diagnostic['blockers'].append('no complete selected donor family')
        else:
            diagnostic['blockers'].append('global exact JSON family count is %d, not 1' % len(matches))

        if not row['stem']:
            row['keep_original'] = True
            row['warnings'].append('精确数据绑定证据不足：默认保留MMD原材质（可在映射表手动选择JSON）；详见binding_evidence')
            message = '%02d %s: %s' % (row['slot'], row['name'], row.get('unresolved_reason', '无法关联'))
            errors.append(message)
            slot_errors.append(message)
    return duplicate_proofs, geometry


def _evaluate_mme_archives(rows, mats, arm, entries, duplicate_proofs, geometry):
    """判定经严格证明的低 Alpha 加算 MME 重复叠层，默认归档关闭并记录完整证据。"""
    alpha_cache = {}
    for row, mat in zip(rows, mats):
        if not row.get('preserve_source_texture') or not row.get('stem'):
            continue
        if (row.get('atlas_region') or {}).get('empty'):
            continue
        proof = duplicate_proofs.get(mat.as_pointer())
        blockers = []
        if row.get('role') == 'fx':
            blockers.append('fx role is preserved rather than auto-archived as MME duplicate')
        if proof is None:
            blockers.append('no globally unique exact duplicate proof; specialized inference is not proof')
        blockers.extend(_mme_morph_blockers(arm, mat))
        raster_evidence = []
        if proof:
            identity = proof[0]
            md = next((m for m in entries if _json_identity(m, row['texture_overrides'])[0] == identity[0]), None)
            detached = resources.preview_backface_culling(md, row['role']) if md is not None else None
            effect_cull = resources.native_preview_culling(mat, detached, preserve_source_texture=True)
            for donor_row, donor_mat in zip(rows, mats):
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
        if not _static_image(base_image):
            blockers.append('base source is not a static FILE/GENERATED image')
        sphere_image = _mme_sphere_image(mat)
        base_ptr = base_image.as_pointer() if hasattr(base_image, 'as_pointer') else id(base_image)
        if base_ptr in alpha_cache:
            alpha = alpha_cache[base_ptr]
        else:
            alpha = alpha_cache[base_ptr] = _alpha_range(base_image)
        additive = str(getattr(mat.mmd_material, 'sphere_texture_type', '')) == '2'
        if not additive:
            blockers.append('source sphere mode is not ADD')
        if sphere_image is None:
            blockers.append('no readable static native sphere source')
        if alpha is None or alpha[1] > .35:
            blockers.append('complete source alpha is not proven within [0, .35]')
        if blockers:
            row['effect_diagnostic'] = {'policy': 'PRESERVE', 'blockers': blockers}
            row['warnings'].append('未默认关闭：MME重复效果证明不足；保留分部。手动恢复也不等于原MME效果复现。')
            continue
        identity, donors = proof
        own = geometry[mat.as_pointer()]['triangles']
        row['effect_policy'] = 'MME_DUPLICATE_OFF'
        row['effect_evidence'] = {
            'schema': 'exact-oriented-corners.v1', 'source_alpha_range': alpha,
            'sphere_texture_type': '2', 'sphere_source_readable': True,
            'static_source_images': True, 'donor_effect_sidedness_equal': True,
            'final_raster_culling_equal': True, 'raster_coverage': raster_evidence,
            'triangle_overlap': 1., 'triangles': sum(own.values()), 'unmatched_triangles': 0,
            'comparison': 'exact same-object oriented corner multiset, all UV/weights/ShapeKeys',
            'global_candidate_families': 1, 'json_path': identity[0],
            'donor_slots': sorted({r['slot'] for r in donors}),
            'material_morph_control': False,
        }
        row['archive'] = True
        row['warnings'].append('精确重复、全局唯一JSON族、无独立材质Morph的低Alpha加算源层：本渲染器默认关闭并归组保留。不是删除、原发色修正或原MME效果等效认证。')


CANDIDATE_CACHE_BYTES = 64 << 20


def _clear_unresolved_warnings(row):
    """绑定成功后撤掉"保留 MMD 原材质"的提示，避免面板与结果自相矛盾。"""
    row['warnings'][:] = [w for w in row['warnings'] if '精确数据绑定证据不足' not in str(w)]


def _resolve_uv_fallback(rows, mats, meshes, entries, index, loaded_by_path, cache, errors, slot_errors):
    """对名字/缩略图都没证明出 JSON 身份的源槽，按 UV 采样比对候选贴图。

    准入只看"有没有身份"：没有 JSON、没有保留源贴图、不是加法叠层、角色属于身体族。
    已经有最近邻 atlas 猜测但没匹配到 JSON 的槽同样要比较——那正是最缺证据的一类
    （0.8.28 曾把这类槽整类跳过，诺姆的"扣"槽因此始终拿不到 UV 诊断）。
    接受后只借用候选的数据贴图并保留 PMX 底色与 Alpha；解码结果在一次扫描内复用。
    """
    if not meshes or texture_fingerprint.np is None:
        return
    paths = sorted(loaded_by_path)
    mask_paths = {}
    decoded = {}
    decoded_bytes = 0

    def read_candidate(path):
        nonlocal decoded_bytes
        if path in decoded:
            return decoded[path]
        pixels = texture_fingerprint.read_rgba(loaded_by_path[path])
        size = int(getattr(pixels, 'nbytes', 0) or 0)
        if decoded_bytes + size <= CANDIDATE_CACHE_BYTES:
            decoded[path] = pixels
            decoded_bytes += size
        return pixels

    def read_mask(path):
        if path not in mask_paths:
            mask_paths[path] = _family(path, index).get('_OtherDataTex')
        ref = mask_paths[path]
        if not ref:
            return None
        images = sys.modules['bpy'].data.images
        try:
            image = images.load(str(ref), check_existing=False)
        except (OSError, RuntimeError):
            return None
        try:
            image.colorspace_settings.name = 'Non-Color'
            return texture_fingerprint.read_rgba(image)
        finally:
            images.remove(image)

    for row, mat in zip(rows, mats):
        if (row['stem'] or row.get('preserve_source_texture')
                or _additive_overlay(row['name'])
                or row['role'] not in {'body', 'hair', 'wing', 'stocking', 'weapon'}):
            continue
        if not 2 <= len(paths) <= texture_fingerprint.MAX_CANDIDATES:
            row['uv_match'] = {'method': 'UV_SKIPPED', 'count': len(paths)}
            continue
        points, border = texture_fingerprint.slot_samples(meshes, mat)
        if not len(points) and not len(border):
            continue
        source = texture_fingerprint.read_rgba(_base_image(mat))
        ranked = texture_fingerprint.rank(points, border, source, (
            (path, read_candidate(path)) for path in paths), read_mask)
        row['uv_match'] = ranked
        if not ranked['accepted']:
            continue
        path = ranked['path']
        previous_atlas = row.get('atlas_path')
        trial = {**row, 'evidence': list(row['evidence']), 'warnings': []}
        _find_compatible_jsons(mat, row['role'], path, entries, index, trial, cache, _base_image(mat), {})
        if not trial['stem']:
            ranked.update(accepted=False, reason='NO_COMPATIBLE_JSON')
            continue
        message = '%02d %s: %s' % (row['slot'], row['name'], row.get('unresolved_reason', '无法关联'))
        for diagnostics in (errors, slot_errors):
            if message in diagnostics:
                diagnostics.remove(message)
        row.update(trial, atlas_path=path, keep_original=False, preserve_source_texture=True, confidence=.85)
        if path != previous_atlas:
            row.pop('atlas_region', None)   # 旧 atlas 的空区结论对新贴图不再成立
        row.pop('unresolved_reason', None)
        _clear_unresolved_warnings(row)
        row['evidence'].append('UV像素：仅借用候选数据贴图，保留 PMX 源底色及 Alpha')


ATLAS_ROLE_MAX_DISTANCE = .003
# 一个图集可能被多个域共用（Norma 的 Face 图集同时给 face/eye/eyebrow 用）。
# 反推时取主域：脸部图集的域是 face，眼/眉只是它的使用者。
ATLAS_DOMAIN_PRIORITY = (
    'face', 'body', 'hair', 'stocking', 'weapon', 'fx',
    'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'mouth', 'eyebrow', 'eye',
)


def _atlas_domain(path, entries, index):
    """该图集命中的 JSON 语义域（按 ATLAS_DOMAIN_PRIORITY 取主域）；无命中返回空。"""
    target = str(Path(path).resolve())
    roles = set()
    for md in entries:
        ref = md.textures.get('_MainTex')
        try:
            main = str(Path(index.find(ref)).resolve()) if ref and index.find(ref) else ''
        except (ValueError, OSError):
            main = ''
        if main and main == target:
            roles.add(_json_role(md))
    roles -= {'prop', 'hair_shadow'}
    for role in ATLAS_DOMAIN_PRIORITY:
        if role in roles:
            return role
    return ''


def _resolve_atlas_domain(rows, mats, entries, index, cache, errors, slot_errors):
    """名字没有证据的槽按贴图来源反推语义域，只借用数据，保留源底色与 Alpha。

    准入：未解析、名字无角色证据、最近图集与源底色几乎同图（32px MAE <= .003）。
    贴图来源本身就是域证据，比名字可靠。脸部图集被 face/eye/eyebrow 共用时按主域 face 反推；
    主脸槽已经占用 face 域，此时同图集的其它槽只能是脸部贴花/挂件，按 face_decal 处理。
    """
    face_owner = any(r['role'] == 'face' and r['stem'] for r in rows)
    for row, mat in zip(rows, mats):
        if row['stem'] or row.get('preserve_source_texture') or _additive_overlay(row['name']):
            continue
        if row['role_evidence'] != 'default-unconstrained':
            continue
        candidates = row.get('atlas_candidates') or []
        if not candidates or candidates[0]['distance'] > ATLAS_ROLE_MAX_DISTANCE:
            continue
        role = _atlas_domain(candidates[0]['path'], entries, index)
        if not role:
            continue
        target_role = 'face_decal' if role == 'face' and face_owner else role
        if target_role == row['role']:
            continue
        trial = {**row, 'role': target_role, 'evidence': list(row['evidence']),
                 'warnings': list(row['warnings'])}
        _find_compatible_jsons(mat, target_role, candidates[0]['path'], entries, index,
                               trial, cache, _base_image(mat), {})
        if not trial['stem']:
            continue
        message = '%02d %s: %s' % (row['slot'], row['name'], row.get('unresolved_reason', '无法关联'))
        for diagnostics in (errors, slot_errors):
            if message in diagnostics:
                diagnostics.remove(message)
        row.update(trial, keep_original=False, preserve_source_texture=True, confidence=.80,
                   role=target_role, outline=outline_for_role(target_role))
        row['role_evidence'] = 'atlas-domain'
        row.pop('unresolved_reason', None)
        _clear_unresolved_warnings(row)
        row['evidence'].append(
            '图集语义域：最近图集 %s 的 32px MAE=%.4f，按 %s 域借用数据参数；保留 PMX 源底色/Alpha'
            % (Path(candidates[0]['path']).name, candidates[0]['distance'], target_role))
        row['warnings'].append(
            '名字无法推断角色，按贴图来源反推为 %s 域：仅借用数据参数，不证明原游戏绑定' % target_role)


def _explain_uv_candidates(rows, entries, index):
    """Explain candidate JSON support and de-prioritize cross-domain conflicts for review."""
    paths = {candidate['path'] for row in rows for candidate in
             (row.get('uv_match') or {}).get('candidates', ())}
    if not paths:
        return
    materials = {path: [] for path in paths}
    for material in entries:
        ref = material.textures.get('_MainTex')
        if not ref:
            continue
        try:
            resolved = index.find(ref)
        except (ValueError, OSError):
            continue
        path = str(Path(resolved).resolve()) if resolved else ''
        if path in materials:
            materials[path].append(material)

    def domain(role):
        if role in FACE_ROLES:
            return 'face'
        if role in {'stocking', 'weapon', 'wing'}:
            return 'body'
        return role

    used = {}
    for row in rows:
        if row.get('stem') and row.get('atlas_path'):
            used.setdefault(row['atlas_path'], []).append(row)
    for row in rows:
        result = row.get('uv_match') or {}
        candidates = result.get('candidates')
        if not candidates:
            continue
        choice_stems = {choice['stem'] for choice in row['choices'] if choice.get('same_role')}
        target = domain(row['role'])
        for candidate in candidates:
            path = candidate['path']
            matches = sorted({md.stem for md in materials[path] if md.stem in choice_stems})
            candidate['compatible_json'] = matches[:4]
            occupied = used.get(path, ())
            candidate['conflicting_slots'] = [] if matches else [
                other['slot'] for other in occupied if domain(other['role']) != target
            ]
        candidates.sort(key=lambda candidate: (
            bool(candidate['conflicting_slots']), not bool(candidate['compatible_json']),
            candidate.get('pixel_error', 1.), -(candidate.get('boundary') or 0.), candidate['path'],
        ))
        high = bool(result.get('accepted'))
        result['confidence'] = 'confirmed' if high else 'review' if candidates[0]['compatible_json'] else 'low'


def _finalize_plan_rows(rows, mats, meshes, entries, index, result):
    """补齐 MatCap 兜底、候选列表、脸部数学 SDF 锚点、加法叠层继承与稀疏透明检测。"""
    entries_by_path = {str(Path(m.path).resolve()): m for m in entries}
    for row in rows:
        md_resolved = entries_by_path.get(row.get('json_path') or '')
        if md_resolved is not None:
            _apply_matcap_fallbacks(row, md_resolved, index)
            row['unresolved_states'] = dict(Counter(item.get('state', 'missing') for item in row.get('unresolved', {}).values()))
    for row in rows:
        row['choices'] = _choices(row, entries, index)
    _explain_uv_candidates(rows, entries, index)

    math_face_ptrs = {mat.as_pointer() for row, mat in zip(rows, mats) if row.get('math_face_sdf')}
    if math_face_ptrs and meshes:
        try:
            result['face_uv_anchor'] = detect_face_uv_anchor(meshes, math_face_ptrs)
        except Exception:
            import logging
            logging.getLogger(__name__).warning('face_uv_anchor 检测失败，回退默认落区', exc_info=True)
            result['face_uv_anchor'] = None

    _inherit_additive_overlay(rows)
    result['summary'] = {
        'materials': len(mats),
        'mapped': sum(bool(r['stem']) for r in rows),
        'unresolved': sum(not r['stem'] for r in rows),
    }

    scan_source_alpha(rows, mats, meshes)


def scan_source_alpha(rows, mats, meshes):
    """Sample native alpha on slots whose output uses the original image."""
    uv_alpha_cache = {}
    for row, mat in zip(rows, mats):
        if row.get('role') not in {'body', 'wing', 'stocking', 'weapon', 'hair'}:
            continue
        if not (row.get('preserve_source_texture') or row.get('keep_original')):
            continue
        eff_img = _base_image(mat)
        stats = slot_uv_alpha_stats(meshes, mat.as_pointer(), eff_img, alpha_cache=uv_alpha_cache)
        alpha_range = stats['range'] if stats else _alpha_range(eff_img)
        if alpha_range is not None:
            row['alpha_range'] = alpha_range
            row['transparent_auto'] |= (stats['has_alpha_lt90'] if stats else alpha_range[0] < .92)
        if stats and stats['is_sparse_alpha']:
            row['sparse_alpha_blend'] = True
            row['evidence'].append(
                '贴图UV区域几乎全透明(alpha<0.1占比%.0f%%，均值%.3f)，自动启用透明混合'
                % (stats['frac_cutout'] * 100.0, stats['mean'])
            )


def plan(materials, meshes, arm, resource_dir='', *, mode='GAME_JSON') -> dict:
    if mode == 'PMX_STYLIZED':
        from . import pmx_classify
        return pmx_classify.plan_pmx(materials, meshes, arm)
    mats = list(materials)
    warnings, errors, slot_errors, additive_overlays = [], [], [], []
    result = {
        'profile': None, 'rows': [], 'errors': errors, 'slot_errors': slot_errors,
        'warnings': warnings, 'additive_overlays': additive_overlays, 'resource_dir': '',
        'material_names': [m.mmd_material.name_j or m.name for m in mats],
        'original_bones': len(arm.data.bones), 'catalog': [], 'resource_hashes': {},
    }
    if not str(resource_dir or '').strip():
        errors.append('必须选择包含对应角色 JSON 与贴图的资源目录。')
        return result
    try:
        root = resources.normalize_root(resource_dir)
        catalog = resources.resolve_catalog(root)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        errors.append('资源目录无法解析: ' + str(exc))
        return result
    result['resource_dir'] = root
    warnings.extend(catalog.get('warnings', []))
    warnings.extend('资源目录诊断: ' + str(e) for e in catalog.get('errors', []))
    entries = list(catalog['materials'])
    index = catalog['index']
    result['catalog'] = [{
        'stem': m.stem, 'path': str(m.path), 'textures': dict(m.textures),
        'resolution': getattr(m, 'resolution', {}), 'unresolved': getattr(m, 'unresolved', {}),
    } for m in entries]
    if not entries:
        errors.append('目录没有可解析的游戏材质 JSON。')
        return result
    seen_stems = {}
    dup_stems = []
    for md in entries:
        key = str(md.stem).casefold()
        if key in seen_stems:
            dup_stems.append((md.stem, seen_stems[key], str(md.path)))
        else:
            seen_stems[key] = str(md.path)
    if dup_stems:
        for stem, first_path, second_path in dup_stems:
            errors.append(
                f'资源目录内存在同名材质 JSON「{stem}」，请只保留一份后再扫描：{first_path} 与 {second_path}'
            )

    bpy = sys.modules.get('bpy')
    cache, loaded, thumbs, binding_candidates, loaded_by_path, pixel_cache = {}, [], {}, {}, {}, {}
    paths = set()
    for md in entries:
        ref = md.textures.get('_MainTex')
        if ref:
            try:
                p = index.find(ref)
            except (ValueError, OSError):
                p = None
            if p:
                paths.add(str(Path(p).resolve()))
    for p in Path(root).rglob('*'):
        if p.is_file() and p.suffix.lower() in {'.png', '.tga', '.dds', '.bmp', '.jpg', '.jpeg'} and re.search(r'_d$', p.stem, re.I):
            paths.add(str(p.resolve()))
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
                im = bpy.data.images.load(path, check_existing=False)
                loaded.append(im)
                loaded_by_path[path] = im
                thumbs[path] = _thumbnail(im, cache)
            except (RuntimeError, OSError):
                warnings.append('无法解码候选贴图: ' + path)

    try:
        for slot, mat in enumerate(mats):
            name = result['material_names'][slot]
            role = classify_name(name)
            mmd = mat.mmd_material
            row = {
                'slot': slot, 'name': name, 'stem': '', 'role': role,
                'role_evidence': 'name-token' if _role_is_explicit(name, role) else 'default-unconstrained',
                'state': 'AUTO', 'alpha': float(mmd.alpha),
                'transparency': 'AUTO', 'transparent_auto': looks_transparent(name, role, mmd.alpha),
                'sourceAlpha': float(mmd.alpha),
                'outline': outline_for_role(role),
                'palette': None, 'archive': False, 'backend': 'GAME_JSON', 'confidence': 0.,
                'evidence': [], 'warnings': [], 'texture_overrides': {},
                'preserve_source_texture': False, 'keep_original': False, 'choices': [],
                'switches': {}, 'unresolved_states': {}, 'render_overlay': True,
            }
            result['rows'].append(row)
            role, atlas, base_img = _match_slot_atlas(
                mat, role, row,
                size_buckets=size_buckets, hash_cache=hash_cache, ensure_thumbs=_ensure_thumbs,
                thumbs=thumbs, cache=cache, loaded_by_path=loaded_by_path, pixel_cache=pixel_cache,
                meshes=meshes,
            )
            _find_compatible_jsons(mat, role, atlas, entries, index, row, cache, base_img, binding_candidates)

        duplicate_proofs, geometry = _resolve_unresolved_by_geometry(
            result['rows'], mats, meshes, binding_candidates, additive_overlays, errors, slot_errors,
        )
        _resolve_uv_fallback(result['rows'], mats, meshes, entries, index, loaded_by_path, cache, errors, slot_errors)
        _resolve_atlas_domain(result['rows'], mats, entries, index, cache, errors, slot_errors)
        _evaluate_mme_archives(result['rows'], mats, arm, entries, duplicate_proofs, geometry)
        _finalize_plan_rows(result['rows'], mats, meshes, entries, index, result)
    finally:
        for im in loaded:
            if bpy.data.images.get(im.name) == im:
                bpy.data.images.remove(im)
    return result
