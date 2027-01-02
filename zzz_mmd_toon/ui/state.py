# SPDX-License-Identifier: GPL-3.0-or-later
"""插件偏好设置、材质映射行数据与场景设置 PropertyGroup。"""
import json
import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from ..core import characters, update_check
from ..core.constants import is_additive_overlay
from ..core.ui_hooks import _POPULATING
from ..mapping import resources, user_mapping
from ..scene import renderer, stage_presets
from ..shader import viewport_preview
from . import live_tune, slot_highlight

_ADDON_PACKAGE = (__package__ or 'zzz_mmd_toon.ui').rpartition('.')[0] or 'zzz_mmd_toon'

ROLE_ITEMS = [(x, label, '') for x, label in (
    ('UNASSIGNED', '默认身体'), ('face', '脸 / SDF'), ('body', '身体 / 衣物'), ('hair', '头发'), ('wing', '翅膀'),
    ('stocking', '丝袜'), ('weapon', '武器'), ('fx', '特效 / 粒子'),
    ('eye', '眼白 / 虹膜'), ('eyebrow', '眉睫 / 线条'), ('face_decal', '脸部贴花（不透刘海）'),
    ('eye_shadow', '无贴图眼影'), ('eye_shadow_texture', '贴图眼影'), ('eye_highlight', '眼高光'), ('mouth', '口腔 / 牙齿'))]
STATE_ITEMS = [(x, x, '') for x in ('AUTO', 'OPAQUE', 'BLEND', 'CLIP', 'HASHED')]
PRESET_ITEMS = [(x, label, '') for x, label in (
    ('cloth', '布料（默认）'), ('skin', '皮肤'), ('leather', '皮革 / 漆皮'),
    ('stocking', '丝袜（菲涅尔透肉）'), ('metal', '金属（Chrome + MatCap）'),
    ('weapon', '武器（高对比金属）'), ('hair', '头发（发丝高光）'),
    ('emissive', '自发光（Bloom）'), ('fx', '特效 / 粒子（加色/透明）'))]
FACE_SHADE_ITEMS = [
    ('AUTO', '自动（3D 脸部 SDF 烘焙优先）', '有效脸部几何优先烘焙 16-bit 双通道 3D SDF；几何退化时，对称 UV 回退纯数学 SDF，否则用 3D 椭球平滑法线'),
    ('SDF_AUTO', '强制自动脸部 SDF', '优先烘焙 16-bit 双通道 3D SDF，无有效几何时回退 512×512 纯数学 UV 锚点 SDF'),
    ('ELLIPSOID_3D', '3D 头部椭球平滑法线', 'UV 无关平滑脸部阴影，适配原神/星铁/鸣潮/非对称 UV 模型'),
    ('CUSTOM_SDF', '自定义外部 SDF 贴图', '手动指定 FaceLightmap（Non-Color）贴图文件'),
]


def clear_scan(self, context):
    if _POPULATING[0]:
        return
    self.rows.clear()
    self.scan_directory = ''
    self.scan_root = None
    self.scan_mode = ''
    self.scan_slots = ''
    self.unmapped_ack = False
    self.profile_label = ''
    self.status = '材质目录已改变，请扫描，或直接点击一键配置并渲染。'
    self.status_kind = 'info'


class ZZZ_Preferences(bpy.types.AddonPreferences):
    bl_idname = _ADDON_PACKAGE

    auto_check_updates: BoolProperty(
        name='启动时自动检查 GitHub 更新',
        description='打开 Blender 启用插件后后台异步检查最新版（优先 GitHub 原域名，超时自动切换镜像源；离线或失败时静默跳过）',
        default=True,
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text='渲染场景、着色器、描边与合成器均由插件代码生成，无需另选 .blend。')
        layout.label(text='不含角色模型、骨骼、角色贴图或游戏资源 JSON。')
        layout.label(text='需已启用 MMD Tools；面向官方 Blender 5.3 原生 NPR 管线。')
        box = layout.box()
        box.prop(self, 'auto_check_updates')
        row = box.row(align=True)
        row.operator('zzz_toon.check_update', icon='URL')
        info = update_check.get_state()
        if info.get('status') == 'update_available':
            op = row.operator('wm.url_open', text='前往下载 v' + info['latest'], icon='IMPORT')
            op.url = info['url']
        if info.get('message'):
            box.label(text=info['message'], icon='INFO' if info['status'] != 'error' else 'ERROR')




def remember_mapping(settings):
    names = {row.slot: row.source_name for row in settings.rows}
    rows = mapping(settings)
    scene = settings.id_data
    if settings.scan_root is not None:
        settings.scan_root['zzz_mapping_draft'] = json.dumps(user_mapping.encode(rows, names), ensure_ascii=False)
        return '当前角色'
    if characters.REGISTRY in scene and scene.get(characters.ACTIVE):
        member = characters.resolve_character(scene, scene.get(characters.ACTIVE))
        member.root['zzz_mapping_draft'] = json.dumps(user_mapping.encode(rows, names), ensure_ascii=False)
        return '当前角色'
    raw_dir = str(settings.scan_directory or settings.resource_dir or '').strip()
    if raw_dir and not settings.no_resource_mode:
        return user_mapping.save(bpy.path.abspath(raw_dir), rows, names)
    return ''


def _save_cull(self, context):
    if _POPULATING[0]:
        return
    settings = self.id_data.zzz_toon
    try:
        remember_mapping(settings)
    except (RuntimeError, OSError, TypeError, ValueError) as exc:
        settings.status, settings.status_kind = '材质决策保存失败：%s' % exc, 'warn'


def _toggle_unproven_overlays(self, context):
    """一键隐藏/显示「未证明的加法叠层」集合（默认显示）。"""
    scene = self.id_data
    if isinstance(scene, bpy.types.Scene) and renderer.set_overlay_visibility(scene, self.show_unproven_overlays):
        self.status, self.status_kind = '叠层集合被其他场景共用，已保留集合的渲染状态。', 'warn'


def _toggle_keep_original(self, context):
    if _POPULATING[0]:
        return
    scene = getattr(self, 'id_data', None) or getattr(context, 'scene', None)
    settings = getattr(scene, 'zzz_toon', None) if scene is not None else None
    if settings and settings.no_resource_mode:
        self.backend = 'MMD_ORIGINAL' if self.keep_original else 'PMX_STYLIZED'
    if settings is not None:
        try:
            remember_mapping(settings)
        except (RuntimeError, OSError, TypeError, ValueError):
            pass


from ..shader.special_surfaces import OPTIONS as SPECIAL_SURFACE_ITEMS


class ZZZ_MappingRow(bpy.types.PropertyGroup):
    special_surface: EnumProperty(name='特殊着色', items=SPECIAL_SURFACE_ITEMS, default='NONE', update=_save_cull)
    slot: IntProperty()
    source_name: StringProperty()
    stem: StringProperty(name='JSON stem', description='精确 JSON 文件名（不含扩展名），不可用共享主贴图代替语义（简单说：这一块对应哪个游戏材质文件）')
    role: EnumProperty(name='域', items=ROLE_ITEMS)
    pmx_preset: EnumProperty(name='质感预设', items=PRESET_ITEMS, default='cloth')
    pmx_hair_spec_mode: EnumProperty(
        name='头发高光模式',
        items=[
            ('AUTO', '自动检测', '自动判断贴图是否自带手绘亮环，避免双重高光过曝（简单说：带高光就不重复叠）'),
            ('PROCEDURAL', '强制程序高光', '始终叠加绝区零发带高光（简单说：强制加一层卡通发亮）'),
            ('TEXTURE', '仅原图', '关闭程序发带高光，仅保留贴图本身绘制的高光（简单说：只用原图亮边）'),
        ],
        default='AUTO',
        description='控制纯 PMX 头发是否叠加程序发带高光（简单说：防止头发原图自带亮环时过曝发白）',
    )
    pmx_auto_metal_parts: BoolProperty(
        name='自动识别五金小配件',
        default=True,
        description='仅纯 PMX 布料/皮革/丝袜槽有效：自动识别共享贴图里的纽扣/拉链等小配件并赋予金属质感（简单说：让扣子变金属，衣服不变铁皮）',
    )
    face_shade_mode: EnumProperty(name='脸部阴影', items=FACE_SHADE_ITEMS, default='AUTO')
    face_sdf_source: EnumProperty(name='脸部 SDF', items=resources.BUILTIN_FACE_SDF_ITEMS, default='AUTO', update=_save_cull,
        description='默认优先角色目录贴图；缺失时自动匹配 4 张内置通用 SDF 或数学自适应兜底，特殊脸型可手选或指定本地贴图（简单说：控制脸部卡通阴影形状的图）')
    face_sdf_path: StringProperty(name='自定义 SDF', subtype='FILE_PATH', default='', update=_save_cull)
    state: EnumProperty(name='状态', items=STATE_ITEMS, default='AUTO')
    alpha: FloatProperty(name='Alpha', min=0., max=1., default=1.)
    outline: FloatProperty(name='描边宽度', min=0., max=5., default=0.)
    palette_json: StringProperty(default='null')
    archive: BoolProperty(default=False)
    backend: EnumProperty(name='着色来源', items=[
        ('GAME_JSON', '游戏JSON与贴图', '按原材质槽独立关联JSON、域和状态'),
        ('PMX_STYLIZED', '纯PMX仿绝区零', '无需游戏JSON/贴图，按PMX原贴图与质感预设构建'),
        ('MMD_ORIGINAL', '保留MMD原材质', '该槽没有足够证据或由用户决定保留，不套用游戏着色'),
    ], default='GAME_JSON')
    user_selected: BoolProperty(default=False)
    cull: EnumProperty(name='背面剔除', items=[('AUTO','自动','按游戏材质的 _Cull/_DoubleSided 决定'),
        ('ON','开','强制开启：隐藏背面；头发、披风等双面薄片会出现缺失'),('OFF','关','强制关闭：双面显示；会露出法线朝内的内层')], default='AUTO', update=_save_cull)
    transparency: EnumProperty(name='透明材质', items=[('AUTO','自动','材质名含镜片/玻璃/薄纱，或PMX Alpha<1 时按透明处理'),
        ('ON','透明','强制透明/半透明：不透明度 = 材质Alpha × 贴图Alpha；该槽不生成描边'),('OFF','不透明','忽略贴图Alpha，按普通身体材质')],
        default='AUTO', update=_save_cull)
    transparent_auto: BoolProperty(default=False)
    keep_original: BoolProperty(name='保留MMD原材质', default=False, update=_toggle_keep_original,
        description='该槽不套用游戏着色，保持PMX原材质；不会参与描边（简单说：保留模型原本的样子，不加卡通效果）')
    render_overlay: BoolProperty(name='渲染该叠层', default=True,
        description='名字以 + 结尾的重复层（髮+ / 后发+ / 外套+ 等）。发黑或多出一层时，只把这个槽关掉，其它材质不受影响（简单说：多余发黑的透明叠层，单独关掉它）')
    reversed_normals: BoolProperty(default=False)
    warning_text: StringProperty(default='')
    evidence_json: StringProperty(default='{}')


_CHOICE_EMPTY = [('', '无', '')]  # Blender C++ 层会长期持有动态 Enum 字符串裸指针，必须持久化复用避免 UAF 崩溃
_CHOICE_NONE = [('', '无可选JSON', '')]
_CHOICE_CACHE = {}


def clear_choice_cache():
    _CHOICE_CACHE.clear()


def _choice_items(self, context):
    scene = getattr(context, 'scene', None) or getattr(self, 'id_data', None)
    settings = getattr(scene, 'zzz_toon', None) if scene is not None else self
    if settings is None or not 0 <= settings.row_index < len(settings.rows):
        return _CHOICE_EMPTY
    raw = settings.rows[settings.row_index].evidence_json or '{}'
    cached = _CHOICE_CACHE.get(raw)
    if cached is not None:
        return cached
    try:
        choices = json.loads(raw).get('choices') or []
    except (ValueError, TypeError, AttributeError):
        return _CHOICE_NONE
    items = [(
        c['stem'],
        c['stem'] + ('（域不同）' if not c.get('same_role') else '（内置公共SDF）' if c.get('builtin_face_sdf') else '（缺SDF·数学兜底）' if c.get('math_face_sdf') else ''),
        '',
    ) for c in choices[:80]] or _CHOICE_NONE
    if len(_CHOICE_CACHE) >= 256:
        _CHOICE_CACHE.pop(next(iter(_CHOICE_CACHE)))
    _CHOICE_CACHE[raw] = items
    return items


class ZZZ_Settings(bpy.types.PropertyGroup):
    look_name: StringProperty(name='外观名称', default='当前外观')
    look_categories: EnumProperty(name='外观类别', options={'ENUM_FLAG'},
        items=[('look', '画面', '', 1), ('material', '材质', '', 2), ('light', '灯光', '', 4), ('post', '后期', '', 8)],
        default={'look', 'material', 'light', 'post'})
    showcase_scope: EnumProperty(name='取景角色', default='ALL', items=[
        ('ALL', '所有可见角色', ''), ('ACTIVE', '当前角色', ''), ('SELECTED', '选中的角色', ''),
    ])
    showcase_framing: EnumProperty(name='展示构图', items=[
        ('FACE', '面部特写', ''), ('HALF', '半身', ''), ('FULL', '全身', ''), ('BACK', '背面', ''),
    ], default='FULL')
    main_light: PointerProperty(name='主光', type=bpy.types.Object, poll=live_tune._is_sun, update=live_tune._set_main_light,
                                description='选一盏已有的日光灯作主光：方向、颜色、强度驱动着色；留空为内置 Sun')
    face_light: PointerProperty(name='面部主光', type=bpy.types.Object, poll=live_tune._is_sun, update=live_tune._set_face_light,
                                description='可选独立面部日光灯（仅驱动脸部阴影/高光方向；留空则跟随主光）')
    live_outline_scale: FloatProperty(name='实时描边倍率', min=.05, max=5., default=1.,
                                      get=live_tune._get_live_outline, set=live_tune._set_live_outline,
                                      description='配置后实时调整所有分部描边几何节点 Global Scale（无需重新配置）（简单说：随时调全身黑线粗细）')
    lut_mode: EnumProperty(name='3D LUT 模式',
                           items=[('0', '关闭', '禁用角色 3D LUT 调色，输出原始着色器颜色'),
                                  ('1', '内置仿游戏 LUT', '使用纯数学实时生成的 1024×32 浮点 EXR 调色表，还原绝区零电影感对比与高光'),
                                  ('2', '外部自定义 LUT', '使用手动加载的 1024×32 (.dds / .exr / .png) 调色表')],
                           get=live_tune._get_lut_mode, set=live_tune._set_lut_mode,
                           description='控制角色 3D LUT 调色表模式：模拟绝区零电影感色彩与高光过渡（仅作用于角色；F12 渲染后调节实时刷新）（简单说：给角色套一层电影感调色滤镜）')
    lut_strength: FloatProperty(name='LUT 强度', min=0.0, max=1.0, default=1.0, subtype='FACTOR',
                                get=live_tune._get_lut_strength, set=live_tune._set_lut_strength,
                                description='3D LUT 调色混合比例：0=关闭调色（原色），1=全量应用游戏风格调色（F12 渲染后调节实时刷新）（简单说：调色滤镜开多浓）')
    view_exposure: FloatProperty(name='曝光', min=-3.0, max=3.0, default=0.0,
                                 get=live_tune._get_view_exposure, set=live_tune._set_view_exposure,
                                 description='色彩管理曝光：视口 Rendered 与 F12 即时生效，-0.2 左右可压掉过亮的高光')
    view_temperature: FloatProperty(name='白平衡温度', min=4500.0, max=10000.0, default=6500.0,
                                    get=live_tune._get_view_temperature, set=live_tune._set_view_temperature,
                                    description='白平衡色温（K）：6500 为中性，调高偏冷（去黄），调低偏暖；视口即时生效（简单说：画面偏黄往高调，偏蓝往低调）')
    view_tint: FloatProperty(name='白平衡色调', min=-50.0, max=50.0, default=0.0,
                             get=live_tune._get_view_tint, set=live_tune._set_view_tint,
                             description='白平衡绿-品红色调：0 为中性，正值偏品红，负值偏绿；视口即时生效')
    lut_exposure: FloatProperty(name='LUT 曝光', min=0.1, max=4.0, soft_min=0.5, soft_max=2.0, default=1.0,
                                get=live_tune._get_lut_exposure, set=live_tune._set_lut_exposure,
                                description='进入 3D LUT 调色前的角色线性曝光倍率：1.0 为默认，调大提亮画面与高光、调小压暗（简单说：调色前先调角色整体明暗）')
    lut_contrast: FloatProperty(name='输出对比度', min=0.5, max=2.0, soft_min=0.7, soft_max=1.6, default=1.12,
                                get=live_tune._get_lut_contrast, set=live_tune._set_lut_contrast,
                                description='角色渲染输出中灰枢轴对比度：1.0=原样，默认 1.12 增强暗部扎实感与通透度（F12 渲染后调节实时刷新）（简单说：拉大亮暗反差让画面更通透）')
    bloom_enabled: BoolProperty(name='启用多级 Bloom', get=live_tune._get_bloom_enabled, set=live_tune._set_bloom_enabled,
                                description='启用原生高度归一化多尺度 Bloom：让白衣、发丝高光、自发光饰品与边缘光产生柔和外溢光晕（简单说：让高亮和发光处泛出柔光）')
    bloom_mode: EnumProperty(
        name='Bloom 模式',
        items=[
            ('1', '游戏 4 层宽核（推荐）', '低阈值四级递进宽核柔光（接近绝区零实机空气泛光）', '', 1),
            ('0', '经典 3 级金字塔', '紧凑三级光晕，保留旧版观感', '', 0),
        ],
        default='1',
        get=live_tune._get_bloom_mode, set=live_tune._set_bloom_mode,
        description='选择游戏实机风格的 4 层宽核泛光或经典 3 级紧凑光晕（简单说：选柔和大气或紧凑锐利的发光效果）',
    )
    bloom_threshold: FloatProperty(name='Bloom 阈值', min=0.0, max=10.0, soft_max=3.0, default=0.58,
                                   get=live_tune._get_bloom_threshold, set=live_tune._set_bloom_threshold,
                                   description='触发 Bloom 泛光的最低线性亮度门槛：默认 0.58 让白衣/发丝/边缘光自然泛光，调高(如 1.0)只对自发光生效（简单说：多亮的地方才开始发光）')
    bloom_intensity: FloatProperty(name='Bloom 强度', min=0.0, max=3.0, soft_max=1.5, default=0.72,
                                   get=live_tune._get_bloom_intensity, set=live_tune._set_bloom_intensity,
                                   description='Bloom 光晕叠加浓度：0=无光晕，默认 0.72 通透柔和，建议范围 0.30~1.00（简单说：发光光晕有多明显）')
    bloom_radius: FloatProperty(name='光晕扩散半径', min=0.25, max=2.5, soft_min=0.5, soft_max=1.8, default=1.0,
                                get=live_tune._get_bloom_radius, set=live_tune._set_bloom_radius,
                                description='按画面高度归一化统一缩放 Bloom 各级光晕半径（1080p 与 4K 比例一致）（简单说：发光往外散多远）')
    bloom_soft_glow: FloatProperty(name='空气宽晕权重', min=0.0, max=2.0, soft_max=1.5, default=1.0,
                                   get=live_tune._get_bloom_soft_glow, set=live_tune._set_bloom_soft_glow,
                                   description='控制游戏 4 层宽核模式下 3/4 级大范围柔和空气泛光的占比（简单说：远距离朦胧光晕开多大）')
    bloom_tint: FloatVectorProperty(name='光晕色调', subtype='COLOR', size=4, min=0.0, max=1.0,
                                    default=(1.0, 1.0, 1.0, 1.0),
                                    get=live_tune._get_bloom_tint, set=live_tune._set_bloom_tint,
                                    description='给 Bloom 辉光叠加微弱色调染色，默认纯白无偏色（简单说：给泛光染上一点颜色）')
    rim_brightness: FloatProperty(name='屏幕边缘光强度', min=0.0, max=10.0, soft_max=3.0, default=1.0,
                                  get=live_tune._get_rim_brightness, set=live_tune._set_rim_brightness,
                                  description='屏幕空间深度边缘光亮度：沿受光一侧轮廓勾勒亮边，0=关闭，1.0=默认，逆光/夜景可调高至 1.5~2.0（F12 渲染后调节实时刷新）（简单说：给人物轮廓加一圈逆光亮边）')
    rim_width: FloatProperty(name='屏幕边缘光宽度', min=0.0, max=12.0, default=6.0,
                             get=live_tune._get_rim_width, set=live_tune._set_rim_width,
                             description='屏幕空间深度边缘光宽度：按输出高度自动归一化，0=关闭，6.0=默认，12.0=最宽（F12 渲染后调节实时刷新）（简单说：调轮廓亮边有多粗）')
    chromatic: FloatProperty(name='镜头色散', min=0.0, max=1.0, default=0.0, subtype='FACTOR',
                             get=live_tune._get_chromatic, set=live_tune._set_chromatic,
                             description='镜头径向色散强度：0=完全关闭零糊化；切换「绝区零实机 / 角色展示」或手动调节启用（简单说：画面边缘轻微红蓝错位，增加电影镜头感）')
    eye_opacity: FloatProperty(name='眼睛透刘海', min=0.0, max=1.0, default=0.30, subtype='FACTOR',
                               get=live_tune._get_eye_opacity, set=live_tune._set_eye_opacity,
                               description='前刘海区域眼睛（虹膜/高光）的透出程度；0=不透，1=全透；默认 0.30；需 F12 渲染后查看')
    brow_opacity: FloatProperty(name='眉毛透刘海', min=0.0, max=1.0, default=0.20, subtype='FACTOR',
                                get=live_tune._get_brow_opacity, set=live_tune._set_brow_opacity,
                                description='前刘海区域眉毛/睫毛线条的透出程度；0=不透，1=全透；默认 0.20；需 F12 渲染后查看')
    eye_through_mode: EnumProperty(
        name='眼透模式',
        items=[
            ('HIGH_PRECISION', '高精度双层（默认）', '使用独立眼部视图层合成最清晰的双层眼透（简单说：画质最好，按 F12 看最终效果）'),
            ('LIGHTWEIGHT', '轻眼透（省性能/视口可见）', '不渲染独立眼部视图层，直接在刘海上做柔透并休眠眼透层（简单说：更快且视口就能直接看见眼睛）'),
            ('OFF', '关闭（休眠省性能）', '关闭眼透并休眠独立眼部视图层（简单说：不需要透眼时彻底省掉这部分时间）'),
        ],
        default='HIGH_PRECISION',
        update=live_tune._on_eye_through_mode_change,
        description='切换前刘海透眼的计算方式（简单说：选画质最好、更快省显存，或彻底关闭）',
    )
    eye_layer_optimize: BoolProperty(
        name='眼透层自动提速',
        default=True,
        update=live_tune._on_eye_layer_optimize_change,
        description='在眼透视图层自动排除无关的外部场景集合，主层保留场景；外部光照或遮挡可能微调眼眉效果（简单说：让透明眼层少算背景房间，显著加快渲染）',
    )
    eye_layer_limit_samples: BoolProperty(
        name='眼透层采样上限 16',
        default=True,
        update=live_tune._on_eye_layer_optimize_change,
        description='仅限制自动管理的眼透层采样上限为 16；关闭后跟随主层采样，保留手动指定的采样值（简单说：透明眼层不用拉满采样，画质几乎不变但出图更快）',
    )
    prevent_inter_char_shadow: BoolProperty(
        name='多人角色不互投阴影',
        default=False,
        update=live_tune._on_char_shadow_iso_change,
        description='利用 Light Linking 让角色照常给舞台投射真影，但多人角色间互不投脏影（简单说：双人跳舞时不把黑影甩到对方脸上）',
    )
    carry_slot_tweaks: BoolProperty(
        name='重配时保留单槽手调',
        default=True,
        description='重新配置材质时自动继承之前手动调过的单槽参数（简单说：重配不用从头再调颜色和描边）',
    )
    show_unproven_overlays: BoolProperty(name='显示未证明的加法叠层', default=True,
        update=_toggle_unproven_overlays,
        description='名字以 + 结尾、但无法证明是重复绘制的层。默认渲染（画错可关掉）；取消勾选可一次性隐藏，避免出现黑块')
    skin_smooth: BoolProperty(
        name='近景皮肤剪影平滑',
        default=False,
        update=live_tune._on_skin_smooth_change,
        description='对皮肤区域启用 1 级 Phong 轮廓细分并保真原始法线，消除 85mm 特写下的肩臂折线；默认关闭（关闭时零开销），配置后可随时开关（简单说：拍近景时让肩和手臂线条更圆润）',
    )
    skin_smooth_strength: FloatProperty(
        name='皮肤平滑强度',
        min=0.0, max=1.0, default=0.65, subtype='FACTOR',
        update=live_tune._on_skin_smooth_change,
        description='近景皮肤 Phong 切平面圆弧投影强度（0=无平滑，默认 0.65，1.0=最大圆滑度）（简单说：皮肤边缘磨得多圆滑）',
    )
    chrome_hue: FloatProperty(name='镀铬色相', min=0.0, max=1.0, default=0.49,
        description='有色金属镀铬的色相偏移。0.49=金色(默认)，调到 0.0/0.5 附近得到其他金属色；改后需文件回退再配置')
    chrome_sat: FloatProperty(name='镀铬饱和', min=0.1, max=3.0, default=1.45,
        description='镀铬饱和度乘数，1.45=默认；调低更接近银灰，调高更艳')
    chrome_val: FloatProperty(name='镀铬明度', min=0.1, max=2.0, default=0.87,
        description='镀铬明度乘数，0.87=默认；调高更亮')
    no_resource_mode: BoolProperty(
        name='纯 PMX 免资源（无需 JSON / 贴图目录）',
        default=False,
        update=clear_scan,
        description='默认关闭（使用游戏 JSON/贴图目录）；勾选后可对无解包资源的绝区零及原神/星铁/鸣潮/通用 PMX 直接一键渲染（简单说：只有模型和自带贴图也能直接出图）',
    )
    use_shared_mapping: BoolProperty(name='读取目录内共享映射模板', default=False, update=clear_scan)
    resource_dir: StringProperty(name='必需：对应角色JSON与贴图目录', subtype='DIR_PATH', update=clear_scan,
        description='选择对应角色含Materials/Textures的资源目录；同一算法跨角色关联，不使用角色白名单；未解析项明确报告')
    output_dir: StringProperty(name='输出文件夹', subtype='DIR_PATH')   # not shown: empty = next to the .blend (temp if unsaved)
    keep_runs: IntProperty(name='保留最近输出', min=0, max=50, default=3,
        description='每次配置在输出文件夹下新建一个「仿ZZZ渲染_时间_编号」子目录；超出次数的最旧目录会被自动清理。0 = 不清理')
    rollback_archives: EnumProperty(name='回退点存档', default='FULL',
        items=[('FULL','完整','保存00配置前与01分材质两个回退点（每次约15MB）'),
               ('PRE_ONLY','仅配置前','只保存00配置前回退点（每次约10MB）'),
               ('NONE','不保存','不写回退点，磁盘最省；插件内将无法一键回退')],
        description='每次配置写盘约61MB；缩小回退点存档可显著减少磁盘占用（简单说：决定要不要多存一份备份工程防改坏）')
    rows: CollectionProperty(type=ZZZ_MappingRow)
    row_index: IntProperty(default=0, update=slot_highlight.redraw_on_row_change)
    viewport_eye_preview: BoolProperty(name='视口近似眼透', default=False, update=viewport_preview.refresh_settings)
    fast_preview: BoolProperty(
        name='播放时快速预览', default=False, update=viewport_preview.refresh_settings,
        description='播放时跳过视口皮肤细分、CPU 光栅发影与描边焊接，静止帧与 F12 渲染保持完整画质（简单说：点播放预览舞蹈更流畅，最终出图画质不变）',
    )
    fringe_viewport_fast: BoolProperty(
        name='视口仅快速发影（F12 光栅）', default=False, update=viewport_preview.refresh_fringe_mode,
        description='开启后视口跳过 CPU 光栅发影以提升交互帧率，F12 渲染仍使用完整光栅发影（简单说：拖动看动作不卡顿，正式渲染仍有高清发影）',
    )
    preview_playing: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    choice: EnumProperty(name='候选JSON', items=_choice_items)
    scan_directory: StringProperty()
    scan_root: PointerProperty(type=bpy.types.Object)
    scan_mode: StringProperty()
    scan_slots: StringProperty()
    profile_label: StringProperty()
    status: StringProperty(default='先用 MMD Tools 自行导入 PMX，并选中 MMD 根节点。')
    status_kind: StringProperty(default='info')   # info / warn / error / done: picks the status icon
    checkpoint_path: StringProperty(name='文件回退点', subtype='FILE_PATH')
    ref_fbx_path: StringProperty(
        name='参考原版 FBX（可选）',
        subtype='FILE_PATH',
        description='配置前可选预处理：选择同角色解包原版 FBX，向 PMX 空间投射平滑描边法线、顶点色描边粗细与 UV2/UV3（自动清理临时数据块）（简单说：借原版模型让描边更顺滑整齐）',
    )
    outline_scale: FloatProperty(name='描边倍率', min=.05, max=5., default=1.,
        description='所有材质槽描边宽度的总乘数，和每个槽自己的「描边宽度」相乘；1 为默认，首次配置前设置')
    samples: IntProperty(name='采样', min=1, max=1024, default=32)         # not shown: export settings are the user's own
    resolution: IntProperty(name='高度像素', min=128, max=4096, default=960)   # not shown: preview render height
    unmapped_ack: BoolProperty(default=False)  # first click warns about unmapped slots, second click renders anyway
    stage_preset: EnumProperty(
        name='舞台', items=stage_presets.STAGE_PRESET_ITEMS, default=stage_presets.DEFAULT_STAGE_PRESET,
        update=live_tune._on_stage_preset_change,
        description='一键生成或切换低面数舞台地面与背景（默认无舞台，可随时自选）',
    )
    stage_color: FloatVectorProperty(
        name='舞台主色', subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.20, 0.21, 0.24),
        update=live_tune._on_stage_look_change,
        description='实时调整影棚/地面/展示台表面底色',
    )
    stage_accent_color: FloatVectorProperty(
        name='光环点缀色', subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.82, 1.0, 0.12),
        update=live_tune._on_stage_look_change,
        description='仿绝区零展示圆台外圈发光灯环颜色',
    )
    stage_shadow_strength: FloatProperty(
        name='地面阴影浓度', min=0.0, max=1.0, default=0.50, subtype='FACTOR',
        update=live_tune._on_stage_look_change,
        description='单独调节地面/影棚上的角色投影深浅，不影响角色自身卡通明暗',
    )
    floor_collider: BoolProperty(
        name='刚体防穿透地板（可选）', default=False, update=live_tune._on_floor_collider_change,
        description='在角色脚底生成隐形 PASSIVE 刚体碰撞平面，防止烘焙舞蹈物理时裙摆/长发穿入地板（简单说：加个看不见的地板挡住裙子和头发穿地）',
    )
    aspect_ratio: EnumProperty(
        name='画面比例', items=stage_presets.ASPECT_RATIO_ITEMS, default=stage_presets.DEFAULT_ASPECT_RATIO,
        update=live_tune._on_camera_framing_change,
        description='默认 16:9 横屏，可随时切换竖屏 9:16、4:3 或 1:1 方形',
    )
    framing_preset: EnumProperty(
        name='相机构图', items=stage_presets.FRAMING_PRESET_ITEMS, default=stage_presets.DEFAULT_FRAMING_PRESET,
        update=live_tune._on_camera_framing_change,
        description='自动居中并匹配角色高度，防止上下切边',
    )
    camera_lens: FloatProperty(
        name='焦距 (mm)', min=18.0, max=200.0, default=50.0,
        update=live_tune._on_camera_lens_change,
        description='相机镜头焦距：35mm 广角 / 50mm 标准 / 85mm 特写人像',
    )
    dof_enabled: BoolProperty(
        name='头部自动景深 (DoF)', default=False, update=live_tune._on_camera_dof_change,
        description='启用相机景深并将对焦点绑定到角色 HeadCenter（特写模式强烈推荐）（简单说：自动对焦角色脸部，把背景虚化）',
    )
    dof_fstop: FloatProperty(
        name='光圈 F-Stop', min=0.7, max=16.0, default=2.8,
        update=live_tune._on_camera_dof_change,
        description='景深虚化程度；数值越小背景越柔和（简单说：数字越小，背景虚化越模糊）',
    )
    vmd_camera_yield: BoolProperty(
        name='保留 VMD 相机（自动让位）', default=False,
        description='若已导入舞蹈 VMD 镜头动画，启用后一键构图不再覆盖 VMD 相机位置与旋转（简单说：防止构图按钮弄乱导入好的舞蹈运镜）',
    )
    light_preset: EnumProperty(
        name='灯光氛围', items=stage_presets.LIGHT_PRESET_ITEMS, default=stage_presets.DEFAULT_LIGHT_PRESET,
        update=live_tune._on_light_preset_change,
        description='一键切换主光角度、色温与合成器边缘光/Bloom 氛围（简单说：一键换打光冷暖和辉光感觉）',
    )
    sun_azimuth: FloatProperty(
        name='主光方位角 (°)', min=-180.0, max=180.0, default=-38.0,
        get=live_tune._get_sun_azimuth, set=live_tune._set_sun_azimuth,
        description='水平绕角色旋转主光方向（0° 正前，90° 右侧，±180° 逆光）',
    )
    sun_elevation: FloatProperty(
        name='主光仰角 (°)', min=-15.0, max=85.0, default=34.0,
        get=live_tune._get_sun_elevation, set=live_tune._set_sun_elevation,
        description='主光高度俯仰角；地面投影太阳灯同步联动转向',
    )
    render_preset: EnumProperty(
        name='出图与性能档', items=stage_presets.RENDER_PRESET_ITEMS, default=stage_presets.DEFAULT_RENDER_PRESET,
        update=live_tune._on_render_preset_change,
        description='快速预览(720p) / 高清静帧(1080p) / 60fps舞蹈(1080p轻量化)（简单说：一键切换试光、高清图或流畅舞蹈档位）',
    )
    video_format: EnumProperty(
        name='视频输出格式', items=stage_presets.VIDEO_FORMAT_ITEMS, default=stage_presets.DEFAULT_VIDEO_FORMAT,
        update=live_tune._on_render_preset_change,
        description='选择 60fps 舞蹈档的导出格式（MP4 直出 或 PNG 无损序列帧）',
    )
    motion_include_camera: BoolProperty(
        name='同步倍帧相机动作（含 1 帧硬切保护）', default=True,
        description='30->60fps 时一并处理绑定到相机/父级空物体的 VMD 动作，并保护 1 帧瞬间切镜不产生中间飞镜（简单说：把镜头动作也同步变丝滑 60 帧）',
    )
    physics_ncc_scale: FloatProperty(
        name='非碰撞距离倍率',
        default=1.5,
        min=0.3,
        max=2.0,
        step=10,
        precision=2,
        description='MMD 刚体非碰撞约束检测距离倍率：普通模型建议 1.5（完整），超过 400 个刚体的超重模型建议 0.8（流畅构建与烘焙）（简单说：刚体多选 0.8，计算和烘焙更快）',
    )


def populate(settings, plan):
    _POPULATING[0] = True
    try:
        _populate_rows(settings, plan)
        if 'scan_root' in plan:
            settings.scan_root, settings.scan_mode = plan['scan_root'], plan['mode']
            settings.scan_slots = plan['scan_slots']
    finally:
        _POPULATING[0] = False


def _populate_rows(settings, plan):
    settings.rows.clear()
    settings.unmapped_ack = False
    mode = plan.get('mode', 'GAME_JSON')
    for data in plan['rows']:
        row = settings.rows.add()
        row.slot, row.source_name = data['slot'], data['name']
        row.stem, row.role = data.get('stem') or '', data.get('role') or 'body'
        row.special_surface = data.get('special_surface', 'NONE')
        row.pmx_preset = data.get('pmx_preset') or ('hair' if row.role == 'hair' else 'skin' if row.role == 'face' else row.role if row.role in ('stocking', 'weapon', 'fx') else 'cloth')
        row.pmx_hair_spec_mode = data.get('pmx_hair_spec_mode') or 'AUTO'
        row.pmx_auto_metal_parts = bool(data.get('pmx_auto_metal_parts', True))
        row.face_shade_mode = data.get('face_shade_mode') or 'AUTO'
        row.face_sdf_source = data.get('face_sdf_source') or 'AUTO'
        row.face_sdf_path = data.get('face_sdf_path') or ''
        row.state, row.alpha, row.outline = data.get('state','AUTO'), data.get('alpha',1.), data.get('outline',.34)
        row.palette_json, row.archive = json.dumps(data.get('palette')), data.get('effect_policy')=='MME_DUPLICATE_OFF'
        row.keep_original = bool(data.get('keep_original'))
        row.render_overlay = bool(data.get('render_overlay', True))
        row.cull = data.get('cull') if data.get('cull') in ('AUTO','ON','OFF') else 'AUTO'
        row.transparency = data.get('transparency') if data.get('transparency') in ('AUTO','ON','OFF') else 'AUTO'
        row.transparent_auto = bool(data.get('transparent_auto'))
        row.user_selected = bool(data.get('user_selected'))
        row.backend = 'MMD_ORIGINAL' if row.keep_original else ('PMX_STYLIZED' if mode == 'PMX_STYLIZED' else 'GAME_JSON')
        row.reversed_normals = bool(data.get('reversed_normals'))
        row.warning_text = '\n'.join(str(x)[:100] for x in (data.get('warnings') or [])[:2])
        row.evidence_json = json.dumps({k:data.get(k) for k in ('confidence','evidence','warnings','texture_overrides','preserve_source_texture','resolution','unresolved','switches','unresolved_states','color_override','effect_policy','effect_evidence','choices','user_selected','reversed_normals','alpha_range','math_face_sdf','builtin_face_sdf','uv_match')},ensure_ascii=False)
    settings.scan_directory = plan.get('resource_dir','')
    kept = sum(bool(r.get('keep_original')) for r in plan['rows'])
    if mode == 'PMX_STYLIZED':
        settings.profile_label = '纯 PMX 免资源 · %d / %d 个材质槽已自动分类' % (len(plan['rows']) - kept, len(plan['rows']))
        settings.status = '纯 PMX 扫描完成：已按材质语义、贴图与 UV 自动分类，可直接一键渲染。'
        settings.status_kind = 'done'
    else:
        settings.profile_label = '通用关联 · 无角色白名单 · %d / %d 个材质槽已关联，%d 个保留MMD原材质' % (sum(bool(r.get('stem')) for r in plan['rows']),len(plan['rows']),kept)
        settings.status = '扫描完成：游戏JSON、材质域和状态按原槽保留。'
        settings.status_kind = 'done'
    slot_errors = set(plan.get('slot_errors', []))
    fatal = [e for e in plan.get('errors', []) if e not in slot_errors]
    if fatal:
        settings.status = '资源未就绪（不会报告渲染成功）：\n'+'\n'.join(fatal[:6])
        settings.status_kind = 'error'
    elif kept and mode != 'PMX_STYLIZED':
        settings.status = '%d 个材质槽没有足够证据，将保留MMD原材质；可在“材质映射”中为它们手动选JSON。' % kept
        settings.status_kind = 'warn'
    if plan.get('warnings'):
        settings.status += '\n' + '\n'.join(str(x) for x in plan['warnings'][:5])


def pending(row):
    """A slot nobody mapped (neither automatically nor by the user)."""
    # Additive overlay passes (trailing '+', e.g. 髮+) are dropped from the render on
    # purpose: the asset packs have no counterpart, and rendering them opaque paints
    # the layer behind black. They must never block the configure step.
    if is_additive_overlay(getattr(row, 'source_name', '')):
        return False
    # 法线朝内的槽由 normal_audit.repair 自动改用几何法线渲染，不需要用户处理
    if row.keep_original and getattr(row, 'reversed_normals', False):
        return False
    return bool(row.keep_original and not row.user_selected)


def mapping(settings):
    return [{'slot': r.slot, 'name': r.source_name, 'role': 'body' if r.role == 'UNASSIGNED' else r.role,
             'pmx_preset': r.pmx_preset, 'pmx_hair_spec_mode': r.pmx_hair_spec_mode,
             'pmx_auto_metal_parts': bool(r.pmx_auto_metal_parts),
             'special_surface': r.special_surface, 'face_shade_mode': r.face_shade_mode,
             'face_sdf_source': r.face_sdf_source, 'face_sdf_path': r.face_sdf_path,
             'backend':r.backend, 'alpha': r.alpha, 'state': r.state, 'outline': r.outline, 'cull': r.cull,
             'transparency': r.transparency, 'transparent_auto': r.transparent_auto,
             'palette': json.loads(r.palette_json), 'archive':False, **json.loads(r.evidence_json or '{}'),
             'stem': r.stem, 'keep_original': bool(r.keep_original), 'user_selected': bool(r.user_selected),
             'render_overlay': bool(r.render_overlay)} for r in settings.rows]
