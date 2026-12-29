# SPDX-License-Identifier: MIT
"""`ZZZ_Toon_Core` 公开端口契约定义（78 端口规范，供 Blender 5.3 原生 NPR 与历史后端共用）。"""
import bpy

NAME = 'ZZZ_Toon_Core'
F, C, V, I = 'NodeSocketFloat', 'NodeSocketColor', 'NodeSocketVector', 'NodeSocketInt'

# (panel, name, type, default, min, max) - socket names are part of the public contract.
INPUTS = [
    ('Surface', 'Base Color', C, (0.8, 0.8, 0.8, 1), 0, 1),
    ('Surface', 'Alpha', F, 1.0, 0, 1),
    ('Surface', 'Domain', I, 3, 1, 3),          # 1 face, 2 eye, 3 body
    ('Surface', 'Model Scale', F, 1.0, 0.1, 10),  # 1 = metres; scales contact-shadow / rim / head-sphere reach
    ('Surface', 'Multiply Mode', F, 0.0, 0, 1),  # 1: darken the backdrop (eye shadow overlay)
    ('Surface', 'Additive Mode', F, 0.0, 0, 1),  # 1: additive transparent FX glow overlay
    ('Surface', 'Normal', V, (0, 0, 0), -1, 1),
    ('Surface', 'Normal Blend', F, 1.0, 0, 1),  # lightmap normal vs geometry normal
    ('Surface', 'Light Dir', V, (0.3, -0.6, 0.7), -1, 1),
    ('Surface', 'Albedo Purify', F, 1.0, 0, 1),
    ('Shade', 'Shade Bias', F, 0.0, -2, 2),
    ('Shade', 'AO', F, 1.0, 0, 1),
    ('Shade', 'Contact Strength', F, 1.0, 0, 1),   # near-field AO contact shadow strength (0 = off)
    ('Shade', 'Shadow Softness', F, 2.0, 0, 8),    # ShadowRaycast softness radius
    ('Shade', 'Receive Shadow', F, 1.0, 0, 1),
    ('Shade', 'Light Edge', F, 0.665, 0, 1),
    ('Shade', 'Softness', F, 0.03, 0.001, 0.5),
    ('Shade', 'Shadow Depth', F, 0.33, 0.02, 1),
    ('Shade', 'Lit Bleed', F, 0.0, 0, 1),
    ('Shade', 'Shade Gain', F, 1.0, 0, 3),
    ('Shade', 'Shallow Tint', C, (0.78, 0.66, 0.72, 1), 0, 1),
    ('Shade', 'Deep Tint', C, (0.52, 0.42, 0.55, 1), 0, 1),
    ('Shade', 'Terminator Glow', C, (1.0, 0.88, 0.8, 1), 0, 1),
    ('Shade', 'Detail Dark', F, 0.15, 0, 2),
    ('Shade', 'Glow Amount', F, 1.0, 0, 1),
    ('Shade', 'Skin Mask', F, 0.0, 0, 1),        # 1 on skin (face / material id 0): shade colours get a little more saturation
    ('Specular', 'Spec Mask', F, 0.0, 0, 1),
    ('Specular', 'Spec Size', F, 0.6, 0, 1),
    ('Specular', 'Spec Soft', F, 0.1, 0.01, 1.0),
    ('Specular', 'Glossiness', F, 0.5, 0, 1),
    ('Specular', 'Spec Color', C, (1, 1, 1, 1), 0, 1),
    ('Specular', 'Chrome', F, 1.0, 0, 2),        # metal looks like its matcap (studio reflection) instead of grey diffuse
    ('Specular', 'Chrome Tint', F, 1.0, 0, 1),   # 1: reflection takes the albedo hue at full brightness (gold stays gold)
    ('Specular', 'Metal', F, 0.0, 0, 1),
    ('Specular', 'Metal Diffuse Darken', F, 0.96, 0, 1),
    ('Specular', 'Hair Spec', F, 0.0, 0, 1),    # >0 switches to the hair highlight model; value = strength
    ('Specular', 'Hair Soft', F, 0.5, 0.01, 1.0),
    ('Specular', 'Head Center', V, (0, 0, 1.4), -100, 100),
    ('Specular', 'Head Sphere', F, 0.28, 0, 2.0),  # metres (x Model Scale): head-sphere normals inside this radius
    ('Rim', 'Rim Strength', F, 0.18, 0, 2),
    ('Rim', 'Rim Width', F, 0.6, 0, 5),
    ('Rim', 'Rim Color', C, (1, 1, 1, 1), 0, 1),
    ('Rim', 'Rim Pure', F, 0.0, 0, 1),   # 1 = rim colour is added as-is (hair fresnel), 0 = rim is multiplied by albedo
    ('Rim', 'Rim AOV Strength', F, 0.18, 0, 4),   # colour handed to the compositor's screen-space rim (soft, lit side only); 0 = off
    ('Face', 'Face SDF', F, 0.5, 0, 1),
    ('Face', 'Face SDF Mirror', F, 0.5, 0, 1),
    ('Face', 'Face Soft', F, 0.05, 0.01, 0.5),   # edge softness of the face shadow
    ('Face', 'Face Edge Mirror', F, 0.0, 0, 1),
    ('Face', 'Nose Shade', F, 1.0, 0, 1),        # strength of the painted nose shadow (SDF green blob), only when the light is off to the side
    ('Face', 'Face Edge', F, 0.0, 0, 1),         # SDF green: high = crisp shadow edge (nose, lip) instead of the soft cheek gradient
    ('Face', 'Face Mask', F, 1.0, 0, 1),        # SDF alpha: 0 outside the lit face area (jaw, neck) -> body lighting
    ('Face', 'Face Bias', F, 0.0, -0.5, 0.5),
    ('Face', 'Face Shadow', F, 1.0, 0, 1),      # scales the game's face threshold 1-|light angle|
    ('Face', 'Head Forward', V, (0, -1, 0), -1, 1),
    ('Face', 'Head Right', V, (-1, 0, 0), -1, 1),
    ('Face', 'Face Light Dir', V, (0, 0, 0), -1, 1),
    ('Face', 'Face Spec Mask', F, 0.0, 0, 1),
    ('Face', 'Face Spec Strength', F, 0.06, 0, 2),
    ('Face', 'Nose Line', F, 1.0, 0, 1),         # strength of the nose-tip line (0 = off)
    ('Face', 'Nose Alpha', F, 1.0, 0, 1),        # face texture alpha: <1 marks the painted nose-tip texels
    ('Face', 'Nose Front', F, 0.92, 0, 1),       # view must be this close to head-forward (looking level)
    ('Face', 'Nose Down', F, 0.62, 0, 1),        # same threshold when looking down on the face
    ('Face', 'Nose Color', C, (0.22, 0.08, 0.07, 1), 0, 1),
    ('Face', 'Face Normal Mix', F, 0.0, 0, 1),   # 0: UV Face SDF texture, 1: 3D head-ellipsoid smooth normals
    ('Face', 'Face Ellipsoid Blend', F, 0.88, 0, 1),
    ('MatCap', 'MatCap', C, (0, 0, 0, 1), 0, 1),
    ('MatCap', 'MatCap Alpha', F, 0.0, 0, 1),   # amount (alpha burst x mask)
    ('MatCap', 'MatCap Mode', F, 2.0, 0, 2),    # 0 lerp, 1 add, 2 overlay
    ('Grade', 'Eye Saturation', F, 1.0, 0, 2),
    ('Grade', 'Tone Curve', F, 0.0, 0, 1),
    ('Grade', 'Saturation', F, 1.0, 0, 2),
    ('Grade', 'Exposure', F, 1.0, 0, 4),
    ('Emission', 'Emission Color', C, (0, 0, 0, 1), 0, 1),
    ('Emission', 'Emission Strength', F, 0.0, 0, 20),
    ('Stocking', 'Stocking Amount', F, 0.0, 0, 1),
    ('Stocking', 'Stocking Density', F, 0.65, 0, 1),
    ('Stocking', 'Stocking Skin Color', C, (0.85, 0.64, 0.56, 1), 0, 1),
    ('Stocking', 'Stocking Power', F, 2.2, 0.5, 6.0),
]

DESCRIPTIONS = {
    'Base Color': '基础反照率颜色（来自 _MainTex * _Color）',
    'Alpha': '不透明度或 Multiply 叠加透明度',
    'Domain': '着色域：1=脸部(SDF)，2=眼睛/眉毛，3=身体/头发',
    'Model Scale': '模型尺度（1=标准米制），等比例缩放接触阴影、边缘光深度阈值与头部高光球半径',
    'Multiply Mode': '1=正片叠底叠加模式（用于无贴图眼影）',
    'Additive Mode': '1=透明加色叠层模式（用于粒子与能量特效 FX）',
    'Normal': '切线空间转换后的世界法线；未连接(0,0,0)时使用几何法线',
    'Normal Blend': '法线贴图与模型几何法线的混合比例',
    'Light Dir': '世界空间主光方向（指向光源）',
    'Shade Bias': '明暗偏移（由 LightTex.B 解码，范围 [-2, 2]）',
    'AO': '预留接口：当前着色曲线暂不将 AO 乘入明暗以保持已有渲染观感一致',
    'Contact Strength': '近场 AO 接触阴影强度（0=关闭；越大暗部越实）',
    'Shadow Softness': 'ShadowRaycast 投影软化半径（越大越柔，默认 2.0）',
    'Receive Shadow': '接收实时投影与屏幕空间接触阴影的强度',
    'Light Edge': '亮部与浅阴影分界阈值',
    'Softness': '身体阴影边缘过渡柔化度',
    'Shadow Depth': '浅阴影到深阴影分界偏移',
    'Shade Gain': '阴影整体亮度倍率',
    'Hair Spec': '大于 0 启用头发丝高光模型，数值即高光强度',
    'Hair Soft': '发丝高光阶梯柔和度（0.01~1.0）',
    'Head Center': '头部球心世界坐标（用于发丝高光球面法线，0 半径关闭）',
    'Head Sphere': '发丝高光头部球面法线半径（米 × Model Scale；默认 0.28 覆盖头部与刘海，0 表示关闭）',
    'Rim Strength': '材质内屏幕空间边缘光强度',
    'Rim AOV Strength': '输出到合成器 AOV Rim 的强度（0 关闭）',
    'Nose Shade': '侧面光照时鼻侧投影（FaceMap.G）的锐化强度（0~1）',
    'Albedo Purify': '非皮肤暗部反照率提纯曲线强度（随明暗向暗部渐进施加 1.4375+0.2875*L，受光面保持 1.0 白净，黑丝/极暗织物自动防死黑）',
    'Glossiness': '高光光滑度（乘以 Smooth 通道后动态控 Glossy Roughness）',
    'Spec Soft': '身体/金属高光阈值过渡柔化宽度（由 JSON _ShapeSoftness 驱动）',
    'Metal Diffuse Darken': '金属漫反射压暗系数（1 - k * Metal，默认 0.96 保留金属反光对比）',
    'Face Light Dir': '可选独立面部主光方向（未连接或零向量时自动回退至 Light Dir）',
    'Face Spec Mask': '面部中心高光遮罩（来自 Face Lightmap 绿通道）',
    'Face Spec Strength': '面部中心高光叠加强度',
    'Emission Color': '自发光通道颜色（来自 JSON _EmissionColor[1..5]）',
    'Emission Strength': '自发光强度（_Emission=1 时驱动，支持 HDR >1.0 配合 Bloom）',
    'Face Normal Mix': '脸部阴影模式混合：0=UV Face SDF 贴图（默认），1=UV 无关 3D 头部椭球平滑法线',
    'Face Ellipsoid Blend': '3D 脸部阴影模式下，理想头部椭球法线与模型原始网格法线的混合比例',
    'Stocking Amount': '丝袜透肉模型启用强度（0=关闭，1=启用视角菲涅尔透肉）',
    'Stocking Density': '丝袜织物厚度/密度（越大越不透肉，越接近纯织物颜色）',
    'Stocking Skin Color': '丝袜透出的底层皮肤参考色（线性 RGB）',
    'Stocking Power': '丝袜边缘菲涅尔透肉幂次（控制正面透肉与边缘加厚的过渡锐度）',
}

OUTPUTS = [('Shader', 'NodeSocketShader'), ('Color', C), ('Avatar', F), ('AOV Normal', C), ('AOV Rim', C), ('Hair Front', F)]


NPR_EXTENSION_INPUTS = [
    ('Hair Controls', 'Hair Mode', I, 0, 0, 3),
    ('Hair Controls', 'Painted Hair', F, 0.0, 0, 1),
    ('Hair Controls', 'Sphere Shape', F, 0.0, 0, 1),
    ('Hair Controls', 'Hair Game Strength', F, 1.0, 0, 4),
    ('Hair Controls', 'Hair Sphere Strength', F, 1.0, 0, 4),
    ('Hair Controls', 'Hair Range', F, 0.35, 0.01, 1),
    ('Hair Controls', 'Hair Segment Softness', F, 0.1, 0.01, 1),
    ('Hair Controls', 'Hair Segment Radius', F, 1.0, 0.1, 8),
    ('Hair Controls', 'Hair Width', F, 1.0, 0.2, 2),
    ('Hair Controls', 'Hair Tint', F, 0.25, 0, 1),
    ('Hair Controls', 'Hair Offset', V, (0, 0, 0), -1, 1),
    ('Hair Controls', 'Hair Ellipsoid', V, (1, 1, 1), 0.1, 4),
    ('Hair Controls', 'Hair Debug', I, 0, 0, 5),
    ('Hair Controls', 'Hair Material ID', F, 0.0, 0, 1),
    ('Hair Controls', 'Hair Shadow Tint', C, (1, 1, 1, 1), 0, 1),
    ('Hair Controls', 'Hair Light Tint', C, (1, 1, 1, 1), 0, 1),
    ('Hair Controls', 'Hair Color Curve', F, 1.0, 0.5, 2),
    ('Hair Controls', 'Eye Front Min', F, 0.30, .1, .95),
    ('Hair Controls', 'Eye Look Up', F, 1., 0, 1),
    ('Hair Controls', 'Eye Look Down', F, 1., 0, 1),
    ('Face Controls', 'Fringe Mode', I, 0, 0, 2),
    ('Face Controls', 'Fringe Strength', F, .45, 0, 1),
    ('Face Controls', 'Fringe Offset', F, .03, -.3, .3),
    ('Face Controls', 'Fringe Softness', F, .04, .005, .15),
    ('Face Controls', 'Fringe Color', C, (.47, .40, .52, 1), 0, 1),
    ('Face Controls', 'Fringe Debug', I, 0, 0, 1),
    ('Face Controls', 'Fringe Raster Distance', F, 0., -10, 10),
    ('Face Controls', 'Fringe Raster Coverage', F, 0., 0, 1),
    ('Face Controls', 'Fringe Raster Active', F, 0., 0, 1),
    ('Face Controls', 'Cheek Fill', F, 0.0, 0, 1),
    ('Material Controls', 'Additional Band', F, 0., 0, 1),
    ('Material Controls', 'Skin Protection', F, 0., 0, 1),
    ('Material Controls', 'Material Anisotropy', F, 0., 0, 1),
    ('Material Controls', 'Reflection Tint', C, (1., 1., 1., 1.), 0, 1),
    ('Material Controls', 'MatCap Color Burst', F, 1.0, 0, 4),
]


def make_interface(ng, *, npr=False):
    ng.interface.clear()
    panels = {}
    for pn, name, st, dv, lo, hi in INPUTS + (NPR_EXTENSION_INPUTS if npr else []):
        if pn not in panels:
            panels[pn] = ng.interface.new_panel(pn, default_closed=pn != 'Surface')
        s = ng.interface.new_socket(name, in_out='INPUT', socket_type=st,
                                    parent=panels[pn])
        s.default_value = dv
        if name in DESCRIPTIONS:
            s.description = DESCRIPTIONS[name]
        if st in (F, I):
            s.min_value, s.max_value = lo, hi
        if name == 'Normal':
            s.hide_value = True   # unlinked = zero vector -> geometry normal
    for name, st in OUTPUTS:
        ng.interface.new_socket(name, in_out='OUTPUT', socket_type=st)
