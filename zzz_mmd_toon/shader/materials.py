# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained Goo 4.4 material backend for 仿ZZZ渲染.

The caller supplies appended, authorized algorithm groups through ``configure``.
This module only creates NEW material/image datablocks. It never changes the
supplied groups, meshes, UVs, weights, collections, lighting, view layers or
compositor. Those dependencies, profile state overrides and independent outline
palettes belong to the workflow. No model, resource path or .blend asset is bundled.

Typed RGB values are converted from extended sRGB once; alpha and data vectors
are not gamma converted. Body D.alpha is NOT promoted to opacity. The rendering
limits in the returned diagnostics are part of this backend's public contract.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path

import bpy

from ..core import node_layout
from ..mapping import common, resources
from . import backend, pmx_materials, toon_outline, toon_surface


BACKEND_VERSION = "0.1.0"
DOMAIN_SOCKET = "1: Face, 2: Eye, 3: Body"
ROLES = frozenset((
    "face", "body", "hair", "wing", "stocking", "weapon", "fx",
    "eye", "eyebrow", "face_decal", "eye_shadow", "eye_shadow_texture", "eye_highlight", "mouth",
))
ROLE_DOMAIN = {
    "face": 1, "body": 3, "hair": 3, "wing": 3, "stocking": 3, "weapon": 3, "fx": 2,
    "eye": 2, "eyebrow": 2, "face_decal": 2, "eye_shadow": 2,
    "eye_shadow_texture": 2, "eye_highlight": 2, "mouth": 2,
}
_BODY_ROLES = frozenset(("body", "hair", "wing", "stocking", "weapon"))
# Socks MatCap tint when the stocking albedo is the PMX repaint (game atlas blank there).
STOCKING_SOURCE_MATCAP_TINT = (0.50, 0.52, 0.70)
# Shallow/Deep palette scale for the same case: the PMX repaint is lighter than the game legs.
STOCKING_SOURCE_SHADE_SCALE = (0.55, 0.35)
_EYE_AOV_ROLES = frozenset((
    "eye", "eye_highlight",
))
_BROW_AOV_ROLES = frozenset(("eyebrow",))
_OPAQUE_DOUBLE_ROLES = frozenset(("eye", "mouth"))
_BLEND_DOUBLE_ROLES = frozenset((
    "eyebrow", "face_decal", "eye_shadow", "eye_shadow_texture", "eye_highlight", "fx",
))
_CONFIG = None
_GROUPS = {}
_CATALOG = {}
_TEXTURE_INDEX = None
_IMAGE_CACHE = {}


def _suffix(index):
    return str(index) if index > 1 else ""


def _validate_groups(groups):
    if not isinstance(groups, Mapping):
        raise TypeError("groups must map explicit algorithm keys to appended node groups")
    # The shading groups (ZZZ_Toon_*) are built by toon_surface, so no template group is required.
    chosen = {}
    return chosen


def configure(resource_root: str, groups: dict[str, bpy.types.NodeTree], owner: str):
    """Reset per-run caches and bind resources plus the (now empty) group map.

    Accept a resource root or its Materials directory through resources' own
    normalization API. No existing datablock is removed or repurposed. A failed
    configuration disarms the backend rather than keeping an earlier character's
    resource cache. Call once per workflow run; workflow owns idempotence.
    """
    global _CONFIG, _GROUPS, _CATALOG, _TEXTURE_INDEX, _IMAGE_CACHE
    _CONFIG = None
    _GROUPS = {}
    _CATALOG = {}
    _TEXTURE_INDEX = None
    _IMAGE_CACHE = {}
    backend.require_backend()
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("owner must be a non-empty workflow ownership token")
    chosen = _validate_groups(groups)
    root = Path(resources.normalize_root(resource_root)).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Resource directory does not exist: {root}")
    catalog = {}
    folded = {}
    resolved_catalog = resources.resolve_catalog(str(root))
    for md in resolved_catalog['materials']:
        stem = str(md.stem)
        if stem.casefold() in folded:
            raise ValueError(
                f"Ambiguous material JSON stem {stem!r}: "
                f"{folded[stem.casefold()]} and {md.path}"
            )
        folded[stem.casefold()] = str(md.path)
        catalog[stem] = md
    if not catalog:
        raise ValueError(f"No material JSON catalog entries found in: {root}")
    index = resources.TextureIndex()
    index.add_dir(str(root))
    _CONFIG = {"resource_root": str(root), "owner": owner, "version": BACKEND_VERSION}
    _GROUPS, _CATALOG, _TEXTURE_INDEX = chosen, catalog, index
    return {
        **_CONFIG,
        "catalog_count": len(catalog),
        "groups": {key: group.name for key, group in chosen.items()},
    }


def _material_data(stem):
    if _CONFIG is None:
        raise RuntimeError("Call materials.configure(resource_root, groups, owner) first")
    if not isinstance(stem, str):
        raise TypeError("resource_stem must be an explicit JSON stem")
    if stem.lower().endswith(".json"):
        stem = stem[:-5]
    if not stem or stem in (".", "..") or any(c in stem for c in ("/", "\\", ":")):
        raise ValueError("resource_stem must be an explicit JSON stem, not a path")
    md = _CATALOG.get(stem)
    if md is None:
        raise KeyError(f"Material JSON stem not present in configured catalog: {stem!r}")
    return md


def _finite(value, label):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Non-finite {label}")
    return number


def _srgb_component(value):
    number = _finite(value, "color component")
    # Extended sRGB: do not clip HDR or negative RGB. Alpha never passes here.
    return number / 12.92 if number <= 0.04045 else ((number + 0.055) / 1.055) ** 2.4


def _color(value):
    values = tuple(value)
    if len(values) not in (3, 4):
        raise ValueError("Typed RGB color must contain 3 or 4 components")
    return tuple(_srgb_component(x) for x in values[:3]) + (
        _finite(values[3], "color alpha") if len(values) == 4 else 1.0,
    )


def _plain(value):
    if isinstance(value, (str, bool, int, float)) or value is None:
        return value
    return [float(x) for x in value]


def _set(node, socket_name, value, diagnostics, source="manual"):
    socket = node.inputs.get(socket_name)
    if socket is None:
        raise KeyError(f"{node.node_tree.name} is missing input {socket_name!r}")
    kind = socket.type
    if kind == "BOOLEAN":
        value = bool(_finite(value, socket_name))
    elif kind == "INT":
        value = int(round(_finite(value, socket_name)))
    elif kind == "VALUE":
        value = _finite(value, socket_name)
    elif kind in ("RGBA", "VECTOR"):
        values = tuple(_finite(x, socket_name) for x in value)
        expected = 4 if kind == "RGBA" else 3
        # Unity serializes data vectors in m_Colors as four components. Retain
        # XYZ without applying a color transform; W is not a vector socket input.
        if kind == "VECTOR" and len(values) == 4:
            values = values[:3]
        if len(values) != expected:
            raise ValueError(f"{socket_name}: expected {expected} components, got {len(values)}")
        value = values
    else:
        raise TypeError(f"Unsupported parameter socket type {kind!r}: {socket_name}")
    socket.default_value = value
    diagnostics["parameters"][node.name + "." + socket_name] = {
        "source": source, "value": _plain(socket.default_value),
    }



def _uv(tree, location=(-1200, 0)):
    node = tree.nodes.new("ShaderNodeUVMap")
    node.uv_map = ""
    node.name = "ZZZ UVMap"
    node.location = location
    return node.outputs["UV"]


def cleanup():
    """Release per-run image cache and any unreferenced images created by this run."""
    owner = _CONFIG.get("owner") if _CONFIG else None
    _IMAGE_CACHE.clear()
    if owner:
        for image in list(bpy.data.images):
            if image.get("zzz_owner") == owner and image.users == 0:
                bpy.data.images.remove(image)


def _resolve_texture(md, key, *, required=False, allow_external_lighttex=False):
    reference = md.textures.get(key)
    if not reference:
        if required:
            raise KeyError(f"{md.stem}: required texture property {key} is empty")
        return None
    if key == "_LightTex":
        candidate = Path(reference)
        if candidate.is_absolute() and candidate.is_file():
            if resources.is_builtin_face_sdf_path(reference) or allow_external_lighttex:
                return str(candidate.resolve())
    if key.startswith("_MatCapTex"):
        candidate = Path(reference)
        if candidate.is_absolute() and candidate.is_file():
            if resources.is_builtin_matcap_path(reference):
                return str(candidate.resolve())
            try:
                resolved = candidate.resolve()
                root_path = Path(_CONFIG["resource_root"]).resolve()
                resolved.relative_to(root_path)
                return str(resolved)
            except (OSError, ValueError, TypeError, KeyError):
                pass
    # TextureIndex.find intentionally raises on ambiguity. Never choose a
    # similarly named atlas or silently keep another character's texture.
    path = _TEXTURE_INDEX.find(reference)
    if path is None or not Path(path).is_file():
        raise FileNotFoundError(f"{md.stem} {key}: {reference}")
    return str(Path(path).resolve())


def _preflight_paths(md, role, *, allow_math_face_sdf=False, allow_external_lighttex=False):
    required = {"_MainTex"} if role != "eye_shadow" else set()
    if role == "weapon":
        for opt_key in ("_LightTex", "_OtherDataTex", "_OtherDataTex2"):
            if md.textures.get(opt_key):
                required.add(opt_key)
    elif role in _BODY_ROLES:
        required.update(("_LightTex", "_OtherDataTex", "_OtherDataTex2"))
    elif role == "face" and not (allow_math_face_sdf and not md.textures.get("_LightTex")):
        required.add("_LightTex")
    used = set(required)
    if role in _BODY_ROLES:
        used.update("_MatCapTex" + _suffix(i) for i in range(1, 6))
        if role == "weapon":
            used.update(("_LightTex", "_OtherDataTex", "_OtherDataTex2"))
    elif role in {"eye", "eye_highlight"}:
        used.add("_EyeColorMap")
    paths = {
        key: _resolve_texture(md, key, required=key in required, allow_external_lighttex=allow_external_lighttex)
        for key in sorted(used)
    }
    if role == "face" and allow_math_face_sdf and "_LightTex" not in paths:
        paths["_LightTex"] = None
    # Record all remaining exact references without loading unused textures.
    # Missing/ambiguous referenced assets fail before new datablocks are made.
    unused = {
        key: {"reference": ref, "path": _resolve_texture(md, key)}
        for key, ref in md.textures.items() if key not in used
    }
    return paths, unused


def _tag(datablock):
    datablock["zzz_owned"] = True
    datablock["zzz_owner"] = _CONFIG["owner"]
    datablock["zzz_material_backend_version"] = BACKEND_VERSION


def _cached_image(path, colorspace, new_images):
    key = (path.casefold(), colorspace, "CHANNEL_PACKED")
    image = _IMAGE_CACHE.get(key)
    try:
        valid = image is not None and bpy.data.images.get(image.name) == image
    except ReferenceError:
        valid = False
    if not valid:
        # Never change color space/alpha of a user image through path
        # reuse. Only this run's NEW images may be shared between NEW materials.
        image = bpy.data.images.load(path, check_existing=False)
        new_images.append(image)
        image.name = "ZZZ::" + Path(path).name
        image.colorspace_settings.name = colorspace
        image.alpha_mode = "CHANNEL_PACKED"
        _tag(image)
        image["zzz_source_path"] = path
        image["zzz_resource_root"] = _CONFIG["resource_root"]
        _IMAGE_CACHE[key] = image
    return image


def _texture(tree, md, key, colorspace, uv, diagnostics, paths, new_images, location):
    path = paths.get(key)
    if path is None:
        return None
    image = _cached_image(path, colorspace, new_images)
    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = key
    node.label = f"{key}: {md.textures[key]}"
    node.image = image
    node.interpolation = "Linear"
    node.extension = "REPEAT"
    node.location = location
    if uv is not None:
        tree.links.new(uv, node.inputs["Vector"])
    diagnostics["images"].append({
        "property": key, "reference": md.textures[key], "path": path,
        "image": image.name, "colorspace": colorspace,
        "alpha_mode": image.alpha_mode, "node": node.name,
        "owner": _CONFIG["owner"],
    })
    return node


def _apply_highlight_gain(tree, core, role, diagnostics):
    """Pin the MatCap highlight to a dimmer constant so the fabric stops looking wet.

    The game mask drives MatCap Alpha up to full strength on every body/cloth slot; on
    星见雅 that reads as an oily sheen.  Keep a faint highlight for body/cloth and none on
    hair (hair sheen comes from Hair Spec instead)."""
    socket = core.inputs.get('MatCap Alpha')
    if socket is None:
        return
    value = 0.0 if role == 'hair' else 0.10
    for link in list(socket.links):
        tree.links.remove(link)
    socket.default_value = value
    diagnostics.setdefault('parameters', {})['ZZZ_Toon.MatCapAlpha'] = {
        'source': 'dimmed highlight (body 0.10 / hair 0)',
        'value': value,
    }


def _stocking_opaque_look(tree, core, diagnostics, *, source_albedo=False):
    """Game stockings are dark opaque fabric: texture albedo, cool dark palette, no sheer.

    The HoyoToon reference (Miyabi_LTS42) shades stockings as plain Domain-3 clothing:
    game atlas albedo + a cool dark tint pair, no fresnel bleed, no matcap wash.
    Our body palette (skin pink), Albedo Purify and the socks MatCap turned black tights
    into skin tone, so pin those here.  Values follow the reference material.
    """
    tint = tree.nodes.get('ZZZ_BaseTint')
    if tint is not None and 'Factor' in tint.inputs and not tint.inputs['Factor'].links:
        tint.inputs['Factor'].default_value = 0.0
        diagnostics.setdefault('parameters', {})['ZZZ_Toon.BaseTint'] = {
            'source': 'stocking game look: texture albedo wins over material morph tint',
            'value': 0.0,
        }
    # 参考 HoyoToon Miyabi_LTS42 的腿部：暖棕、柔和的上下渐变、无花纹。
    palette = (
        ('Shallow Tint', (0.292, 0.352, 0.445, 1.0)),
        ('Deep Tint', (0.125, 0.162, 0.223, 1.0)),
    )
    if source_albedo:
        # Albedo is the PMX repaint (game atlas blank there): darken both bands so the
        # shadow side reaches the game's deep tights instead of reading grey.
        palette = tuple((name, tuple(c * k for c in value[:3]) + (1.0,))
                        for (name, value), k in zip(palette, STOCKING_SOURCE_SHADE_SCALE))
        diagnostics.setdefault('parameters', {})['ZZZ_Toon.StockingSourceShade'] = {
            'source': 'stocking on PMX source albedo: darker palette',
            'value': list(STOCKING_SOURCE_SHADE_SCALE),
        }
    for name, value in palette + (('Albedo Purify', 0.0), ('Stocking Amount', 0.0), ('MatCap Alpha', 0.11)):
        socket = core.inputs.get(name)
        if socket is None:
            continue
        for link in list(socket.links):
            tree.links.remove(link)
        socket.default_value = value
    # 绵密织物细节：游戏贴图在腿部没有可见织纹，用一层程序化细网（Object 空间 Voronoi）
    # 轻微调制底色，模拟致密网眼，避免纯平色块的塑料感。
    base = core.inputs.get('Base Color')
    if base is not None and base.links:
        source = base.links[0].from_socket
        coords = tree.nodes.new('ShaderNodeTexCoord')
        weave = tree.nodes.new('ShaderNodeTexVoronoi')
        weave.feature = 'DISTANCE_TO_EDGE'
        weave.inputs['Scale'].default_value = 420.0
        tree.links.new(coords.outputs['Object'], weave.inputs['Vector'])
        ramp = tree.nodes.new('ShaderNodeMapRange')
        ramp.inputs[1].default_value = 0.0
        ramp.inputs[2].default_value = 0.05
        ramp.inputs[3].default_value = 0.88
        ramp.inputs[4].default_value = 1.12
        tree.links.new(weave.outputs['Distance'], ramp.inputs[0])
        combine = tree.nodes.new('ShaderNodeCombineColor')
        for idx in range(3):
            tree.links.new(ramp.outputs[0], combine.inputs[idx])
        detail = tree.nodes.new('ShaderNodeMixRGB')
        detail.blend_type = 'MULTIPLY'
        detail.inputs['Fac'].default_value = 1.0
        detail.label = 'Stocking Weave'
        tree.links.new(source, detail.inputs['Color1'])
        tree.links.new(combine.outputs['Color'], detail.inputs['Color2'])
        tree.links.new(detail.outputs['Color'], base)

    diagnostics.setdefault('parameters', {})['ZZZ_Toon.Stocking'] = {
        'source': 'stocking game look: opaque dark fabric (HoyoToon reference palette)',
        'value': 'no sheer, purify 0, matcap 0.11',
    }


def _core_params(md, diagnostics):
    """JSON overrides for the ZZZ_Toon parameters (key = "_" + name), else the defaults."""
    p = dict(toon_surface.DEFAULTS)
    provided = set()
    for name, default in toon_surface.DEFAULTS.items():
        key = "_" + name
        value = md.get(key)
        if value is None:
            continue
        if name in toon_surface.COLORS:
            value = _color(value)
        elif isinstance(default, int):
            value = int(round(_finite(value, name)))
        else:
            value = _finite(value, name)
        p[name] = value
        provided.add(name)
        diagnostics["parameters"]["ZZZ_Toon." + name] = {"source": key, "value": _plain(value)}
    p['_provided'] = provided
    return p

def _states(surface, md, role, alpha, diagnostics):
    diagnostics["source_states"] = {
        key: value for key, value in md.floats.items()
        if any(token in key.lower() for token in (
            "blend", "cull", "doublesided", "zwrite", "ztest", "render",
            "usealpha", "alphaclip", "cutoff", "stencil",
        ))
    }
    cull, double = md.get("_Cull"), md.get("_DoubleSided")
    # Audited MMD/Goo raster policy: an explicit backface request is not
    # cancelled by the separate double-sided/UV-lighting flag. This is NOT a
    # claim that every original-game or third-party Unity pass uses _Cull.
    cull_flag = resources.preview_backface_culling(md, role)
    transparent = (alpha < 1.0 or md.get("_DstBlend") not in (None, 0.0)
                   or md.get("_RenderType") == 2.0)
    method = ("CLIP" if (md.get("_AlphaClip") or 0) > 0.5
              else "BLEND" if transparent else "HASHED")
    if role in _OPAQUE_DOUBLE_ROLES:
        method = "OPAQUE"
        cull_flag = False
    elif role in _BLEND_DOUBLE_ROLES:
        method = "BLEND"
        cull_flag = False
    applied_blend = backend.apply_surface_render_state(
        surface,
        method,
        cull_flag,
        screen_refraction=False,
    )
    if md.get("_Cutoff") is not None:
        surface.alpha_threshold = _finite(md.get("_Cutoff"), "alpha cutoff")
    if hasattr(surface, "use_transparent_shadow"):
        surface.use_transparent_shadow = (role != "fx")
    if role == "fx" and hasattr(surface, "shadow_method"):
        surface.shadow_method = "NONE"
    diagnostics["preview_states"] = {
        "blend_method": applied_blend,
        "backface_culling": surface.use_backface_culling,
        "shader_alpha": alpha, "domain": ROLE_DOMAIN[role],
    }
    if role in _OPAQUE_DOUBLE_ROLES:
        diagnostics["limits"].append(
            "Eye/mouth base layers use OPAQUE double-sided depth-tested Goo "
            "states; transparent sorting is reserved for decals. "
            "Workflow may apply a separately audited explicit profile state."
        )
    if cull == 1:
        diagnostics["limits"].append(
            "Unity front-face culling cannot be represented by Goo's backface "
            "boolean; this source state needs explicit winding inspection."
        )
    if role in _BODY_ROLES:
        diagnostics["limits"].append(
            "Domain 3 opacity is Alpha only: D.alpha is NOT body/wing/hair opacity. "
            "JSON blend flags do not rewire alpha."
        )
    if any(key in md.floats for key in ("_SrcBlend", "_DstBlend", "_ZWrite", "_StencilComp")):
        diagnostics["limits"].append(
            "Unity blend factors/depth-write/stencil are preserved as metadata. "
            "Goo blend_method is an approximation, not exact Unity render-state translation."
        )


def _aov(tree, name, *, value=None, source=None, location=(0, -400)):
    node = tree.nodes.new("ShaderNodeOutputAOV")
    node.name = name
    node.aov_name = name  # Node UI name alone does NOT select the render AOV.
    node.label = name + " AOV"
    node.location = location
    if source is None:
        node.inputs["Value"].default_value = float(value)
    else:
        tree.links.new(source, node.inputs["Value"])
    return node


def _discard_failed_build(materials, new_images):
    # Only datablocks created by this build are eligible. Earlier successful
    # materials and user images are never removed.
    for material in reversed(materials):
        if bpy.data.materials.get(material.name) == material:
            bpy.data.materials.remove(material, do_unlink=True)
    for image in reversed(new_images):
        if bpy.data.images.get(image.name) == image and image.users == 0:
            for key, cached in list(_IMAGE_CACHE.items()):
                if cached == image:
                    del _IMAGE_CACHE[key]
            bpy.data.images.remove(image)


def build_material(resource_stem: str, role: str = "body", name: str | None = None,
                   color_override=None, alpha_override=None, texture_overrides=None,
                   transparent=False, *, face_sdf_override=None,
                   math_face_sdf: bool = False, face_uv_anchor=None,
                   source_albedo: bool = False, source_name: str | None = None,
                   sparse_alpha: bool = False) -> tuple[bpy.types.Material, bpy.types.Material, dict]:
    """Build a fresh surface/outline pair from an exact JSON stem and role.

    ``color_override`` is display sRGB RGB(A); alpha_override is linear [0, 1].
    Semantic roles are explicit, never inferred from a shared diffuse atlas.
    ``source_albedo`` marks a slot whose base colour comes from the PMX source texture
    (game atlas blank there); stockings then drop the JSON's warm socks MatCap tint.
    Surface nose/OutlineColor inputs are left independent of workflow's outline
    palette. This function does not create shell geometry or configure AOV layers.
    """
    role = str(role).lower()
    if role not in ROLES:
        raise ValueError(f"role must be one of {sorted(ROLES)}, got {role!r}")
    if name is not None and (not isinstance(name, str) or not name):
        raise ValueError("name must be a non-empty material label or None")
    import copy
    md = copy.copy(_material_data(resource_stem))
    md.textures = dict(md.textures)
    if texture_overrides:
        md.textures.update(texture_overrides)
    allow_external_lighttex = False
    if role == "face" and face_sdf_override:
        if face_sdf_override == "MATH_SDF":
            md.textures.pop("_LightTex", None)
            math_face_sdf = True
        else:
            md.textures["_LightTex"] = str(Path(face_sdf_override).resolve())
            math_face_sdf = False
            allow_external_lighttex = True
    alpha = _finite(alpha_override, "alpha override") if alpha_override is not None else (
        0.4 if role == "eye_shadow" else 1.0
    )
    if not 0.0 <= alpha <= 1.0:
        raise ValueError("alpha_override must be finite and in [0, 1]")
    override = _color(color_override) if color_override is not None else None
    paths, unused = _preflight_paths(
        md, role,
        allow_math_face_sdf=bool(math_face_sdf),
        allow_external_lighttex=allow_external_lighttex,
    )
    diagnostics = {
        "backend_version": BACKEND_VERSION, "owner": _CONFIG["owner"],
        "resource_root": _CONFIG["resource_root"], "resource_stem": md.stem,
        "resource_json": str(md.path), "role": role, "domain": ROLE_DOMAIN[role],
        "images": [], "parameters": {}, "packed_matcap_parameters": {}, "limits": [],
        "color_policy": "Typed RGB: one extended sRGB-to-linear conversion; alpha/data unchanged; HDR not clipped",
        "original_groups_modified": False, "old_texture_groups_used": False,
        "unimplemented_texture_properties": unused,
    }
    created, new_images = [], []
    try:
        surface = bpy.data.materials.new(name or f"ZZZ::{role}::{md.stem}")
        created.append(surface)
        surface.use_nodes = True
        tree = surface.node_tree
        tree.nodes.clear()
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        output.location = (600, 200)
        core, maps = toon_surface.nodes(tree, _CONFIG["owner"], output, 200, 200)
        p = _core_params(md, diagnostics)
        domain = ROLE_DOMAIN[role]
        _set(core, "Domain", domain, diagnostics, "explicit semantic role")
        if role == "eye_shadow":
            color, source = override or (0.0, 0.0, 0.0, 1.0), "textureless PMX eye shadow / caller converted override"
        elif override is not None:
            color, source = override, "caller sRGB color override"
        else:
            color, source = p["Color"], "JSON _Color / built-in default"
        diagnostics["parameters"]["ZZZ_Toon.Color"] = {"source": source, "value": _plain(color)}
        diagnostics["parameters"]["ZZZ_Toon.Alpha"] = {
            "source": "caller alpha override" if alpha_override is not None else "explicit role alpha",
            "value": alpha,
        }
        surface.diffuse_color = tuple(color[:3]) + (alpha,)
        _states(surface, md, role, alpha, diagnostics)
        uv = _uv(tree, (-1400, 100))
        main = _texture(tree, md, "_MainTex", "sRGB", uv, diagnostics, paths,
                        new_images, (-1100, 500))
        tex = {"main": None if role == "eye_shadow" else main,
               "light": None, "data": None, "data2": None}
        caps = []
        if role == "eye_shadow":
            diagnostics["limits"].append(
                "eye_shadow is a textureless black PMX overlay with default Alpha=0.4; "
                "use eye_shadow_texture for the distinct textured base-layer variant."
            )
        if role == "eye_shadow_texture":
            diagnostics["limits"].append(
                "Textured eye-shadow uses its exact JSON MainTex and atlas alpha in "
                "Domain 2, with the audited BLEND double-sided decal state and default Alpha=1."
            )
        if role == "mouth":
            diagnostics["limits"].append(
                "Mouth uses Domain 2 and the exact face atlas with OPAQUE double-sided "
                "state; tooth/tongue shading remains a preview approximation."
            )
        data_m = None
        if role in _BODY_ROLES:
            normal = _texture(tree, md, "_LightTex", "Non-Color", uv, diagnostics,
                              paths, new_images, (-1100, 100))
            data_m = _texture(tree, md, "_OtherDataTex", "Non-Color", uv, diagnostics,
                              paths, new_images, (-1100, -250))
            data_a = _texture(tree, md, "_OtherDataTex2", "Non-Color", uv, diagnostics,
                              paths, new_images, (-1100, -600))
            tex.update(light=normal, data=data_m, data2=data_a)
            matcap_on = md.get("_MatCap")
            for i in range(1, 6):
                suffix = _suffix(i)
                mc = _texture(tree, md, "_MatCapTex" + suffix, "sRGB", maps.outputs["MatCap UV"],
                              diagnostics, paths, new_images, (-700, -950 - i * 280))
                if mc is None:
                    continue

                # 袜子专用 matcap (Eff_Matcap_Socks) 是竖条渐变图，用法线采样会在腿上
                # 投出一条硬竖线。只对这张图改用 UV 采样（游戏资源不改，仅换取样坐标）。
                if role == 'stocking' and 'socks' in (mc.image.name or '').lower():
                    for link in list(mc.inputs['Vector'].links):
                        tree.links.remove(link)
                    tree.links.new(uv, mc.inputs['Vector'])
                    mc.projection = 'FLAT'
                burst = p["MatCapColorBurst" + suffix]
                tint = [c * burst for c in p["MatCapColorTint" + suffix][:3]]
                if source_albedo and role == 'stocking' and 'socks' in (mc.image.name or '').lower():
                    # The JSON tint (0.88,0.79,0.75) is tuned for the game's own leg albedo; over
                    # a neutral-grey PMX repaint it turns the tights brown. Use a cool neutral.
                    tint = list(STOCKING_SOURCE_MATCAP_TINT)
                    diagnostics["parameters"]["ZZZ_Toon.MatCapColorTint" + suffix] = {
                        "source": "stocking on PMX source albedo: cool neutral socks tint",
                        "value": list(tint),
                    }
                amount = 0.0 if matcap_on == 0.0 else p["MatCapAlphaBurst" + suffix]
                caps.append((i, mc, tint, amount, p["MatCapBlendMode" + suffix]))
        elif role == "face":
            if paths.get("_LightTex"):
                face = _texture(tree, md, "_LightTex", "Non-Color", uv, diagnostics,
                                paths, new_images, (-1100, 100))
                mirror = tree.nodes.new("ShaderNodeVectorMath")
                mirror.name = "Face mirrored UV: 1-u, v"
                mirror.operation = "MULTIPLY_ADD"
                mirror.location = (-1400, -300)
                mirror.inputs[1].default_value = (-1.0, 1.0, 1.0)
                mirror.inputs[2].default_value = (1.0, 0.0, 0.0)
                tree.links.new(uv, mirror.inputs[0])
                mirrored = _texture(tree, md, "_LightTex", "Non-Color", mirror.outputs["Vector"],
                                    diagnostics, paths, new_images, (-1100, -300))
                mirrored.name = "Face mirrored lightmap"
                tex.update(light=face, data=mirrored)
                diagnostics["limits"].append(
                    "Face uses the JSON-referenced lightmap at UVMap and (1-u,v); "
                    "matching face UV and HeadCenter/HeadForward/HeadRight are workflow dependencies."
                )
            elif math_face_sdf:
                from . import pmx_materials
                sdf_img = pmx_materials.face_sdf_image(_CONFIG["owner"], face_uv_anchor)
                face = tree.nodes.new("ShaderNodeTexImage")
                face.name, face.location = "_LightTex", (-1100, 100)
                face.image = sdf_img
                tree.links.new(uv, face.inputs["Vector"])
                mirror = tree.nodes.new("ShaderNodeVectorMath")
                mirror.name = "Face mirrored UV: 1-u, v"
                mirror.operation = "MULTIPLY_ADD"
                mirror.location = (-1400, -300)
                mirror.inputs[1].default_value = (-1.0, 1.0, 1.0)
                mirror.inputs[2].default_value = (1.0, 0.0, 0.0)
                tree.links.new(uv, mirror.inputs[0])
                mirrored = tree.nodes.new("ShaderNodeTexImage")
                mirrored.name, mirrored.location = "Face mirrored lightmap", (-1100, -300)
                mirrored.image = sdf_img
                tree.links.new(mirror.outputs["Vector"], mirrored.inputs["Vector"])
                tex.update(light=face, data=mirrored)
                diagnostics["limits"].append(
                    "Face JSON has no local _LightTex file; fell back to procedural adaptive math Face SDF."
                )
            else:
                raise KeyError(f"{md.stem}: required texture property _LightTex is missing")
        elif role in {"eye", "eye_highlight"}:
            tex["eye_color"] = _texture(tree, md, "_EyeColorMap", "sRGB", uv, diagnostics,
                                        paths, new_images, (-1100, -250))
        transparent = bool(transparent) and role in _BODY_ROLES
        overlay_name = source_name if source_name is not None else name
        # 仅当 '+' 叠层贴图本身大面积透明（或直接传 '+' 构造名做测试调用）时启用 Additive Mode；
        # 绝不对不透明本体 '+' 槽（如挽昼 体肌+、克拉蕾 面具+）误开自发光加算导致过曝。
        plus_additive = toon_surface.is_additive_overlay(overlay_name) and (
            bool(sparse_alpha) or source_name is None
        )
        is_additive = ((role == "fx" and float(md.get("_DstBlend", 0.0) or 0.0) == 1.0)
                       or plus_additive)
        toon_surface.wire(
            tree, core, maps, role, tex, p, color, alpha, caps,
            transparent=(transparent or role == "fx"),
            additive=is_additive,
        )
        if role in _BODY_ROLES:
            _apply_highlight_gain(tree, core, role, diagnostics)
        if role == "stocking":
            _stocking_opaque_look(tree, core, diagnostics, source_albedo=source_albedo)
        diagnostics["transparent"] = transparent or role == "fx"
        diagnostics["additive"] = is_additive
        if is_additive:
            # Additive overlay (e.g. 髮+ or fx): must not render as an opaque surface or cast shadow.
            backend.apply_surface_render_state(surface, "BLEND", surface.use_backface_culling, screen_refraction=False)
            if hasattr(surface, "use_transparent_shadow"):
                surface.use_transparent_shadow = False
            if hasattr(surface, "shadow_method"):
                surface.shadow_method = "NONE"
            if role != "fx":
                diagnostics["limits"].append(
                    "Additive overlay slot (trailing '+' in the PMX material name): rendered through "
                    "Additive Mode with BLEND, no shadow, painted-alpha opacity."
                )
        elif transparent and sparse_alpha:
            # 几乎全透明贴图槽在 Blender 5.3 下必须走 BLEND(BLENDED)，否则 LightAccumulation
            # 在 DITHERED 管线里会把 Alpha=0 的透明重合区域渲染成黑色不透明块。
            backend.apply_surface_render_state(surface, "BLEND", surface.use_backface_culling, screen_refraction=False)
            if hasattr(surface, "use_transparent_shadow"):
                surface.use_transparent_shadow = False
            if hasattr(surface, "shadow_method"):
                surface.shadow_method = "NONE"
            diagnostics["limits"].append(
                "Sparse-alpha transparent slot: opacity = live material Alpha x painted D.alpha "
                "(Mix of Transparent BSDF and the toon surface, BLEND); no refraction."
            )
        elif transparent:
            diagnostics["limits"].append(
                "Transparent slot: opacity = live material Alpha x painted D.alpha "
                "(Mix of Transparent BSDF and the toon surface, HASHED); no refraction."
            )
        if role == "hair":
            painted = core.inputs.get('Painted Hair')
            if painted is not None and not painted.is_linked:
                diagnostics["limits"].append("缺少有效 M 图或逐段高光造型字段，使用丝带高光")
            _aov(tree, "Hair", source=core.outputs["Hair Front"], location=(-360, 700))
        if role in _EYE_AOV_ROLES:
            _aov(tree, "Eye", value=1.0, location=(500, -300))
        if role in _BROW_AOV_ROLES:
            _aov(tree, "Eyebrow", value=1.0, location=(500, -450))
        diagnostics["aov"] = {
            "Hair": "HairFront" if role == "hair" else None,
            "Eye": 1.0 if role in _EYE_AOV_ROLES else None,
            "Eyebrow": 1.0 if role in _BROW_AOV_ROLES else None,
            "written_by_wrapper": ["Normal", "Rim", "Avatar"],
        }
        if "_EyeColorMap" in md.textures and not tex.get("eye_color"):
            diagnostics["limits"].append(
                "Eye_E / _EyeColorMap is recorded, not implemented by the ZZZ_Toon core; "
                "the preview uses the exact Face D."
            )
        if role == "wing" or "_TransmissionTexture" in md.textures:
            diagnostics["limits"].append(
                "Wing transmission is a preview approximation: _TransmissionTexture "
                "is NOT opacity and is not implemented as physical transmission."
            )
        if unused:
            diagnostics["limits"].append(
                "Unconnected texture properties are recorded explicitly; alternate "
                "emission/effect features are not inferred from similarly named textures."
            )
        outline = bpy.data.materials.new(surface.name + "::Outline")
        created.append(outline)
        outline.use_nodes = True
        ot = outline.node_tree
        ot.nodes.clear()
        out = ot.nodes.new("ShaderNodeOutputMaterial")
        out.location = (350, 0)
        outline_shader = ot.nodes.new("ShaderNodeGroup")
        outline_shader.node_tree = toon_outline.shader_group(_CONFIG["owner"])
        outline_shader.name, outline_shader.label, outline_shader.location = "OutlineShader", "ZZZ_Toon_Outline", (0, 0)
        outline_shader.width = 250
        _set(outline_shader, "Domain", domain, diagnostics, "same semantic role as surface")
        for i in range(1, 6):
            socket = "OutlineColor" + _suffix(i)
            value = tuple(p[socket])
            if role == 'hair':
                # 游戏头发 _OutlineColor 是粉色 (1,0.505,0.505)，直接用会得到紫/粉描边。
                # 改为按该材质基础贴图均值 ×0.35 自适应：黑发近黑、金发偏暖（无角色名）。
                value = common.hair_outline_color(getattr(main, 'image', None))
            _set(outline_shader, socket, value,
                 diagnostics, "already-converted source color; NO second gamma conversion")
        if data_m is not None:
            outline_uv = _uv(ot, (-650, 0))
            om = _texture(ot, md, "_OtherDataTex", "Non-Color", outline_uv,
                          diagnostics, paths, new_images, (-400, 0))
            ot.links.new(om.outputs["Color"], outline_shader.inputs["OtherDataTex"])
        else:
            _set(outline_shader, "OtherDataTex", (1.0, 0.0, 0.0, 1.0), diagnostics,
                 "non-body fixed material id 0; no accidental Face SDF as M")
        if is_additive:
            # Additive overlay passes have no outline of their own; keep a transparent hull.
            ot.nodes.new("ShaderNodeBsdfTransparent")
            ot.links.new([n for n in ot.nodes if n.bl_idname == "ShaderNodeBsdfTransparent"][0].outputs[0], out.inputs["Surface"])
        else:
            ot.links.new(outline_shader.outputs["Shader"], out.inputs["Surface"])
        backend.apply_surface_render_state(outline, "OPAQUE", True, screen_refraction=False)
        diagnostics["outline_policy"] = {
            "independent_palette_applied": False,
            "surface_nose_colors_unchanged": True,
            "algorithm_color_multiplier": 1.0,
            "responsibility": "Workflow ONLY applies independent display-sRGB palette to the outline instance as final linear colour (no gain); never to surface nose color.",
        }
        diagnostics["surface"], diagnostics["outline"] = surface.name, outline.name
        diagnostics["limits"].append(
            "Material pair only: source-style Solidify/GN shell, geometry attributes, "
            "Sun/head bindings and Eye-layer/AOV compositor must be configured by workflow."
        )
        for material in (surface, outline):
            if getattr(material, 'node_tree', None) is not None:
                node_layout.layout_tree(material.node_tree, x_gap=115.0, y_pad=64.0)
            _tag(material)
            material["resource_stem"] = md.stem
            material["preview_role"] = role
            material["source_json"] = str(md.path)
            material["source_states_json"] = json.dumps(
                diagnostics["source_states"], ensure_ascii=False, sort_keys=True,
            )
        surface["preview_limits_json"] = json.dumps(diagnostics["limits"], ensure_ascii=False)
        json.dumps(diagnostics, ensure_ascii=False, allow_nan=False)
        return surface, outline, diagnostics
    except Exception:
        _discard_failed_build(created, new_images)
        raise
