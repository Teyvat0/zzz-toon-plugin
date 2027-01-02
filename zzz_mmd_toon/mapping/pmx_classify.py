# SPDX-License-Identifier: GPL-3.0-or-later
"""跨游戏纯 PMX 免资源材质分类与贴图/透明启发式分析。

无需解包游戏 JSON 或 DNMA 图集目录，不使用任何角色名、预设档或外部资产路径。
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

PMX_ROLES = (
    'face', 'body', 'hair', 'wing', 'stocking', 'weapon', 'fx',
    'eye', 'eyebrow', 'face_decal',
    'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'mouth',
)
PMX_PRESETS = ('cloth', 'skin', 'leather', 'stocking', 'metal', 'weapon', 'hair', 'emissive', 'fx')
FACE_SHADE_MODES = ('AUTO', 'SDF_AUTO', 'ELLIPSOID_3D', 'CUSTOM_SDF')
NO_EDGE = frozenset({
    'eye', 'eyebrow', 'face_decal', 'eye_shadow',
    'eye_shadow_texture', 'eye_highlight', 'mouth', 'fx',
})


def _text(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold()


def _strip_ue_prefix(text):
    text = re.sub(r'\.\d{3}$', '', text.strip())
    return re.sub(r'^(?:mi|m)_', '', text, flags=re.I)


def _has_word(text, words):
    for w in words:
        if re.search(r'(?:^|[^a-z0-9])' + re.escape(w) + r'\d*(?:$|[^a-z0-9])', text):
            return True
    return False


def _tex_basename(mat, node_name):
    tree = getattr(mat, 'node_tree', None)
    node = tree.nodes.get(node_name) if tree else None
    im = getattr(node, 'image', None)
    if im is None:
        return ''
    raw = getattr(im, 'filepath', '') or getattr(im, 'name', '')
    return Path(raw).name if raw else ''


# 含有角色关键字、但并不指向该部位的复合词（B1）。分类前先从名字里剔除，
# 否则 '袖口'→mouth、'项目'→eye、'brown_coat'→eyebrow、'chair'→hair、'surface'→face。
_NEUTRAL_COMPOUNDS = re.compile('|'.join((
    r'chair', r'brown', r'flash', r'splash', r'surface', r'interface', r'preface',
    r'swing', r'balance', r'valance', r'glance', r'ambulance', r'laura',
    '齿轮', '齒輪', '项目', '項目', '目录', '目錄', '目标', '目標', '节目', '節目',
    '科目', '题目', '題目', '条目', '條目',
    '袖口', '领口', '領口', '衣口', '裤口', '褲口', '裙口', '腰口', '口袋', '口罩',
    '面具', '面罩', '面纱', '面紗', '面甲', '面料',
)))
# 英文眉睫词只按词边界匹配（允许 eye 前缀与 L/R 后缀）；中文词仍按子串。
_EYEBROW_EN = re.compile(r'(?<![a-z])(?:eye)?(?:brows?|lash(?:es)?|decals?)[lr]?\d*(?![a-z])')


def _is_generic_placeholder(text):
    cleaned = _strip_ue_prefix(_text(text))
    return bool(re.fullmatch(
        r'(?:material\d*|mat\d*|mesh\d*|untitled\d*|default|新規材質\d*|新規\d*|材质\d*)',
        cleaned,
    ))


def _is_al_emissive(raw_name):
    s = re.sub(r'\.\d{3}$', '', unicodedata.normalize('NFKC', str(raw_name or '')).strip())
    if not s:
        return False
    # 汉字后紧跟 AL（如“神之眼AL”）或下划线/非字母分隔的大写 AL 后缀（避免命中 Metal/Material/Normal）
    return bool(re.search(r'(?:[\u4e00-\u9fff]|[^a-zA-Z]|^)AL\d*$', s))


def is_lip_surface(text):
    """唇部贴片不参与眼透。按独立词匹配，避免 clip、slip 和唇膏道具。"""
    return bool(re.search(
        r'(?<![a-z])lips?(?![a-z])|(?:^|[\s_.+-])(?:嘴唇|上唇|下唇|唇|唇妆|唇妝|唇彩|唇色|口紅|口红)\d*(?=$|[\s_.+-])',
        _text(text)))


def classify_slot_name(
    name_j,
    name_e='',
    mat_name='',
    *,
    base_tex_name='',
    toon_tex_name='',
    enabled_edge=True,
):
    """Classify one PMX material slot semantically across ZZZ/Genshin/HSR/WuWa/MMD."""
    combined_raw = ' '.join(x for x in (name_j, name_e, mat_name) if x)
    parts = [_strip_ue_prefix(_text(x)) for x in (name_j, name_e, mat_name) if x]
    t_raw = ' '.join(parts)
    t = _NEUTRAL_COMPOUNDS.sub(' ', t_raw)
    tex_t = _text(base_tex_name)
    toon_t = _text(toon_tex_name)

    any_sub = lambda tokens: any(tok in t for tok in tokens)
    tex_face_or_eye = any(k in tex_t for k in ('face', 'eye', '颜', '顔', '脸', '臉', '高光', '表情'))

    # 1. 高优先级结构件归 body，避免误命中“发/眼/耳”
    if any_sub((
        '发带', '髪飾', '髮飾', '发饰', '髪飾り', '头饰', '頭飾', '发簪', '耳环', '耳飾', '眼镜', '眼鏡',
        '发卡', '髮卡', '發卡', '发夹', '髮夾', '髪留め', '髪留', '发箍', '髮箍', '髮帶',
        '镜框', '鏡框', '镜片', '鏡片', 'メガネ', 'めがね',
        'hair accessory', 'hair_accessory', 'hairband', 'hairpin', 'glasses', 'earring',
    )) or re.search(r'(?<![a-z])(?:hair[\s_-]*(?:clips?|pins?|bands?)|headband|eyewear|eyeglass(?:es)?|eye[\s_-]+(?:lens(?:es)?|frames?))(?![a-z])', t):
        return 'body'

    # 2. 眼高光
    if (
        any_sub(('目光', '目星', '星目', '目ハイライト', '瞳ハイライト', '眼高光', 'eye_highlight', 'eyehighlight', 'eye_hi', 'eyehi', 'highlight'))
        or (_has_word(t, ('hi',)) and (tex_face_or_eye or '高光' in tex_t or not enabled_edge))
    ):
        return 'eye_highlight'

    # 3. 眼影
    if any_sub(('眼影', '目影', 'eyeshadow', 'eye_shadow')):
        return 'eye_shadow'

    # 4. 脸部贴花 / 腮红 / 表情 / 投影面片（不进 Eye 图层、不写 Eyebrow AOV）
    if (
        is_lip_surface(t)
        or any_sub(('表情', 'cheek', 'blush', '腮红', '臉紅', '脸红', 'hairshadow', 'hair_shadow', '目下'))
        or _has_word(t, ('nose',))
        or ('鼻' in t and not enabled_edge)
    ):
        return 'face_decal'

    # 5. 眉睫 / 双眼皮 / 口线 / 眼框
    if (
        any_sub(('眉', '睫', '二重', '口线', '口線', '目枠', '目縁', '痣'))
        or _EYEBROW_EN.search(t)
        or (_has_word(t, ('mei', 'jie')) and (tex_face_or_eye or not enabled_edge))
    ):
        return 'eyebrow'

    # 6. 眼白 / 虹膜
    if (
        any_sub(('白目', '目白', '眼白', '瞳', '虹彩', 'iris', 'sclera', 'pupil', 'eyewhite', 'eye_white'))
        or _has_word(t, ('eye', 'eyes'))
        or ('目' in t and '目隐' not in t)
        or ('眼' in t and '神之眼' not in t)
        or ((_has_word(t, ('bai',)) or t.strip() == '白') and (tex_face_or_eye or not enabled_edge))
    ):
        return 'eye'

    # 7. 口腔 / 舌 / 齿
    if (
        any_sub(('舌', '齿', '齒', '歯', '牙', 'mouth', 'tongue', 'tooth', 'teeth'))
        or re.search(r'(?:^|[\s_.+-])嘴[巴内內]?\d*(?=$|[\s_.+-])', t)
        or '口' in t
        or (_has_word(t, ('kou', 'she')) and (tex_face_or_eye or not enabled_edge))
    ):
        return 'mouth'

    # 8. 头发（先排除“发光/發光”中的“发”字）
    t_no_glow = t.replace('自发光', '').replace('发光', '').replace('發光', '')
    if (
        any(tok in t_no_glow for tok in ('髪', '髮', '头发', '頭髮', '頭髪', '前发', '后发', '侧发', '刘海', '劉海', 'hair', 'bangs', 'fringe'))
        or _has_word(t_no_glow, ('发',))
    ):
        return 'hair'

    # 9. 翅膀
    if any_sub(('翅', '翼', 'wing', 'feather')):
        return 'wing'

    # 9b. 特效 / 粒子 / 光效
    if (
        any_sub(('特效', '粒子', '光效', '光环', '火焰', '雷电', '魔法阵', 'vfx', 'effect', 'particle', 'aura', 'trail', 'spark', 'flame', 'beam', 'energy', 'laser', 'halo'))
        or _has_word(t, ('fx', 'efx', 'vfx'))
    ):
        return 'fx'

    # 9c. 武器 / 兵器
    if (
        any_sub(('武器', '兵器', '长剑', '大剑', '太刀', '长枪', '步枪', '手枪', '法杖', '盾牌', '弓箭', '镰刀', '匕首', 'weapon', 'sword', 'blade', 'rifle', 'pistol', 'spear', 'lance', 'staff', 'shield', 'dagger', 'scythe', 'katana'))
        or _has_word(t, ('wpn', 'gun', 'bow', 'axe', 'hammer'))
    ):
        return 'weapon'

    # 9d. 丝袜 / 长筒袜 / 连裤袜（排除带金属/扣/链/环/钉等硬饰品的袜饰槽位，落回 body 按金属度渲染）
    if (
        not any_sub(('金属', '扣', '链', '环', '钉', 'metal', 'buckle', 'chain', 'ring'))
        and (
            any_sub(('丝袜', '黑丝', '白丝', '渔网袜', '长筒袜', '连裤袜', '过膝袜', '短袜', '袜', 'タイツ', 'ストッキング', 'ニーソ', 'stocking', 'tights', 'pantyhose', 'fishnet', 'thighhigh', 'kneesock'))
            or _has_word(t, ('sock', 'socks'))
        )
    ):
        return 'stocking'

    # 10. 脸部（排除 平面/画面/表面/内面 等词汇里的“面”）
    t_face_clean = re.sub(r'[平画表内裏背正断侧]面', '', t)
    if any(tok in t_face_clean for tok in ('颜', '顔', '脸', '臉', 'face')) or '面' in t_face_clean:
        return 'face'

    # 11. 对无意义材质名（Material.001 / 新規材質 等）回退读取贴图文件名提示
    if (_is_generic_placeholder(name_j) or _is_generic_placeholder(mat_name)) or not t_raw.strip():
        if any(k in tex_t for k in ('hair', 'bangs', '髪', '髮', '头发')) or any(k in toon_t for k in ('hair',)):
            return 'hair'
        if any(k in tex_t for k in ('face', '颜', '顔', '脸')):
            return 'face'

    return 'body'


def infer_preset(
    name_j,
    name_e='',
    mat_name='',
    role='body',
    *,
    base_tex_name='',
    sphere_tex_name='',
    toon_tex_name='',
):
    """Infer one of 6 stylized material presets from slot metadata."""
    if role == 'hair':
        return 'hair'
    if role == 'stocking':
        return 'stocking'
    if role == 'fx':
        return 'fx'
    if role in {'face', 'mouth'}:
        return 'skin'

    parts = [_strip_ue_prefix(_text(x)) for x in (name_j, name_e, mat_name) if x]
    t = ' '.join(parts)
    sph_t = _text(sphere_tex_name)
    toon_t = _text(toon_tex_name)
    raw_names = (name_j, name_e, mat_name)

    if role == 'weapon':
        if any(tok in t for tok in ('发光', '發光', '自发光', 'emissive', 'emission', 'glow', 'neon', 'energy')) or any(
            _is_al_emissive(r) for r in raw_names
        ):
            return 'emissive'
        return 'weapon'

    if role != 'body' and role != 'wing':
        return 'cloth'

    if any(tok in t for tok in ('发光', '發光', '自发光', 'emissive', 'emission', 'glow', 'neon', '神之眼', 'vision')) or any(
        _is_al_emissive(r) for r in raw_names
    ):
        return 'emissive'

    # 丝袜优先于皮革与皮肤
    if any(tok in t for tok in (
        '丝袜', '黑丝', '白丝', '渔网袜', '长筒袜', '连裤袜', '过膝袜', '短袜', '袜',
        'タイツ', 'ストッキング', 'ニーソ', 'stocking', 'tights', 'pantyhose', 'fishnet', 'thighhigh', 'kneesock',
    )) or _has_word(t, ('sock', 'socks')):
        return 'stocking'

    # 皮革优先于皮肤，防止“皮革/皮靴”被“皮”误判成皮肤
    if any(tok in t for tok in (
        '皮革', '皮靴', '皮带', '皮衣', '皮裤', '革', '靴', '鞋',
        'shoe', 'boot', 'leather', 'latex', 'vinyl', 'pvc', '漆皮',
    )):
        return 'leather'

    if any(tok in t for tok in (
        '铁', '鉄', '金', '银', '銀', '钢', '鋼', '金属', '金屬', '铠', '鎧', '甲',
        '链', '鎖', '锁', '扣', '环', '環', '耳环', '别针', '挂饰', '饰品', '武器', '枪', '剑', '刀',
        'metal', 'iron', 'gold', 'silver', 'armor', 'weapon', 'ring', 'chain', 'buckle', 'brooch',
    )) or any(tok in sph_t for tok in ('metal', 'mc1', 'kinzoku')):
        return 'metal'

    if any(tok in t for tok in (
        '肌', '皮肤', '皮膚', 'skin', 'hada', '手臂', '手', '足', '脚', '腿', '脖', '颈', '首',
        '耳', 'ear', 'finger', 'nail', '指甲', '胸', '腹', '腰', '肩', '背', 'leg', 'arm', 'neck',
    )) or 'skin' in toon_t:
        return 'skin'

    return 'cloth'


from . import common
from ..core.constants import is_additive_overlay
from .common import detect_face_uv_anchor


def _slot_uv_transparent(meshes, mat_ptr, base_img, max_samples=480, alpha_cache=None):
    """复用 common.slot_uv_alpha_stats 采样槽位 UV 区域 Alpha，返回 (has_true_alpha, all_empty, range_pair)。"""
    stats = common.slot_uv_alpha_stats(
        meshes, mat_ptr, base_img, max_samples=max_samples, alpha_cache=alpha_cache,
    )
    if stats is None:
        return None
    return stats['has_alpha_lt90'], stats['all_empty'], stats['range']


def _default_outline(role, *, is_additive_overlay=False, pmx_alpha=1.0):
    if role in NO_EDGE or is_additive_overlay or float(pmx_alpha) < 0.05:
        return 0.0
    if role == 'face':
        return 0.24
    if role == 'weapon':
        return 0.24
    if role == 'stocking':
        return 0.26
    return 0.34


def plan_pmx(materials, meshes, arm) -> dict:
    """Build a zero-resource stylized plan for any imported PMX character."""
    mats = list(materials)
    meshes = list(meshes or ())
    warnings = []
    errors = []
    material_names = [
        (getattr(getattr(m, 'mmd_material', None), 'name_j', '') or m.name)
        for m in mats
    ]
    result = {
        'profile': None,
        'mode': 'PMX_STYLIZED',
        'rows': [],
        'errors': errors,
        'slot_errors': [],
        'warnings': warnings,
        'resource_dir': '',
        'material_names': material_names,
        'original_bones': len(arm.data.bones) if arm and getattr(arm, 'data', None) else 0,
        'catalog': [],
        'resource_hashes': {},
    }

    alpha_cache = {}
    thumb_cache = {}
    raw_info = []
    for slot, mat in enumerate(mats):
        mmd = getattr(mat, 'mmd_material', None)
        name_j = getattr(mmd, 'name_j', '') or mat.name
        name_e = getattr(mmd, 'name_e', '') or ''
        pmx_alpha = float(getattr(mmd, 'alpha', 1.0))
        enabled_edge = bool(getattr(mmd, 'enabled_toon_edge', True))
        sphere_type = str(getattr(mmd, 'sphere_texture_type', '0'))
        base_tex_name = _tex_basename(mat, 'mmd_base_tex')
        sphere_tex_name = _tex_basename(mat, 'mmd_sphere_tex')
        toon_tex_name = _tex_basename(mat, 'mmd_toon_tex')
        base_img = common._base_image(mat)

        role = classify_slot_name(
            name_j, name_e, mat.name,
            base_tex_name=base_tex_name,
            toon_tex_name=toon_tex_name,
            enabled_edge=enabled_edge,
        )
        if role == 'eye_shadow':
            thumb = common._thumbnail(base_img, thumb_cache)
            if thumb is None or (max(thumb[1]) - min(thumb[1])) < 0.015:
                role = 'eye_shadow'
            else:
                role = 'eye_shadow_texture'

        ptr = base_img.as_pointer() if hasattr(base_img, 'as_pointer') else id(base_img)
        if base_img is not None:
            if ptr not in alpha_cache:
                alpha_cache[ptr] = common._alpha_range(base_img)
            alpha_range = alpha_cache[ptr]
        else:
            alpha_range = None

        raw_info.append({
            'slot': slot,
            'mat': mat,
            'base_img': base_img,
            'name': name_j,
            'name_e': name_e,
            'pmx_alpha': pmx_alpha,
            'enabled_edge': enabled_edge,
            'sphere_type': sphere_type,
            'base_tex_name': base_tex_name,
            'sphere_tex_name': sphere_tex_name,
            'toon_tex_name': toon_tex_name,
            'role': role,
            'alpha_range': alpha_range,
        })

    # 若同一模型既有带描边的主 face 槽，又有无描边的辅助 face 槽（如鸣潮 MI_Face / TDA face01），
    # 将无描边槽降级为 face_decal，避免两套脸部光照叠加冲突。
    has_edged_face = any(item['role'] == 'face' and item['enabled_edge'] for item in raw_info)
    face_ptrs = set()
    uv_alpha_cache = {}

    for item in raw_info:
        role = item['role']
        notes = []
        if role == 'face' and not item['enabled_edge'] and has_edged_face:
            role = 'face_decal'
            notes.append('无描边辅助脸部槽降级为贴花域（避免遮挡主脸阴影）')

        name_norm = _text(item['name'])
        is_plus_overlay = is_additive_overlay(item['name'])
        has_name_alpha = any(k in name_norm for k in (
            '镜片', '鏡片', '玻璃', '透明', '薄纱', 'レンズ', 'ガラス', 'lens', 'glass', 'sheer', 'transparent',
        ))
        ar = item['alpha_range']
        uv_stats = common.slot_uv_alpha_stats(
            meshes, item['mat'].as_pointer(), item['base_img'], alpha_cache=uv_alpha_cache,
        )
        uv_alpha = (uv_stats['has_alpha_lt90'], uv_stats['all_empty'], uv_stats['range']) if uv_stats is not None else None
        sparse_alpha = bool(uv_stats and uv_stats['is_sparse_alpha'])
        if uv_alpha is not None:
            tex_has_alpha, tex_all_empty, ar = uv_alpha
        else:
            tex_has_alpha = ar is not None and ar[0] < 0.92
            tex_all_empty = ar is not None and ar[1] < 0.02
        low_alpha_add = (
            (is_plus_overlay or item['sphere_type'] == '2')
            and ar is not None and ar[1] <= 0.45
        )
        transparent_auto = False
        if role == 'fx':
            transparent_auto = True
        elif role in {'body', 'wing', 'stocking', 'weapon'}:
            transparent_auto = bool(
                item['pmx_alpha'] < 0.999 or has_name_alpha or tex_has_alpha or is_plus_overlay
            )
        elif role == 'hair':
            # 部分 TDA 发型发梢带半透 Alpha 抠图
            hair_trans = (uv_alpha[0] if uv_alpha is not None else (ar is not None and ar[0] < 0.85))
            transparent_auto = bool(item['pmx_alpha'] < 0.999 or has_name_alpha or hair_trans)
            if transparent_auto:
                notes.append('检测到发梢 Alpha 抠图，自动开启头发透明与禁用错误实体描边')

        if item['pmx_alpha'] < 0.05 or tex_all_empty:
            notes.append('低/零 Alpha 备用或Morph槽：已保留原生 Alpha 联动并默认关闭描边')
        if is_plus_overlay or low_alpha_add:
            notes.append('检测到 +/低Alpha MME 叠层：已标记透明并默认关闭描边防重影')

        preset = infer_preset(
            item['name'], item['name_e'], item['mat'].name, role,
            base_tex_name=item['base_tex_name'],
            sphere_tex_name=item['sphere_tex_name'],
            toon_tex_name=item['toon_tex_name'],
        )
        outline = _default_outline(
            role,
            is_additive_overlay=(is_plus_overlay or low_alpha_add or tex_all_empty),
            pmx_alpha=item['pmx_alpha'],
        )
        if role == 'face':
            face_ptrs.add(item['mat'].as_pointer())

        fx_additive = bool(
            role == 'fx' and (
                is_plus_overlay or item['sphere_type'] == '2'
                or any(k in name_norm for k in ('add', 'glow', 'flame', 'spark', 'beam', 'energy', 'laser', '光', '焰', '雷', '电', '发光'))
            )
        )
        hair_painted_band = False
        if role == 'hair':
            try:
                from . import pmx_surface_detect
                hair_painted_band = bool(pmx_surface_detect.detect_hair_painted_band(meshes, item['mat'], arm))
            except Exception:
                hair_painted_band = False
            if hair_painted_band:
                notes.append('检测到原图自带手绘高光带：自动抑制程序天使环防过曝（可切「强制程序高光」）')
        row = {
            'slot': item['slot'],
            'name': item['name'],
            'stem': 'PMX:' + preset,
            'role': role,
            'pmx_preset': preset,
            'pmx_hair_spec_mode': 'AUTO',
            'hair_painted_band': hair_painted_band,
            'pmx_auto_metal_parts': preset in {'cloth', 'leather', 'stocking'},
            'face_shade_mode': 'AUTO',
            'face_sdf_path': '',
            'role_evidence': 'pmx-semantic-heuristic',
            'state': 'AUTO',
            'alpha': float(item['pmx_alpha']),
            'transparency': 'AUTO',
            'transparent_auto': transparent_auto,
            'sparse_alpha_blend': sparse_alpha,
            'cull': 'AUTO',
            'sourceAlpha': float(item['pmx_alpha']),
            'outline': outline,
            'palette': None,
            'archive': False,
            'backend': 'PMX_STYLIZED',
            'confidence': 0.90,
            'evidence': ['纯 PMX 免资源模式', f'域={role}', f'质感={preset}'],
            'warnings': notes,
            'texture_overrides': {},
            'preserve_source_texture': True,
            'keep_original': False,
            'choices': [],
            'fx_additive': fx_additive,
            'switches': {
                'emission': preset == 'emissive' or role == 'fx',
                'emissive': preset == 'emissive' or role == 'fx',
                'matcap': preset in {'metal', 'leather', 'weapon', 'stocking'},
                'additive': fx_additive,
            },
            'unresolved_states': {},
            'alpha_range': ar,
        }
        result['rows'].append(row)

    face_anchor = detect_face_uv_anchor(meshes, face_ptrs)
    result['face_uv_anchor'] = face_anchor
    if face_anchor is not None:
        if face_anchor['symmetric']:
            warnings.append(
                '脸部 UV 对称（mid_u=%.3f, nose_v=%.3f）：自动生成自适应数学 Face SDF。'
                % (face_anchor['mid_u'], face_anchor['nose_v'])
            )
        else:
            warnings.append(
                '脸部 UV 非对称/非常规排布（mid_u=%.3f）：自动切换 3D 头部椭球平滑光照，避免脏影。'
                % face_anchor['mid_u']
            )
    elif face_ptrs:
        warnings.append('未检测到脸部 UV 锚点：将采用 3D 头部椭球平滑光照。')

    result['summary'] = {
        'materials': len(mats),
        'mapped': len(mats),
        'unresolved': 0,
    }
    return result
