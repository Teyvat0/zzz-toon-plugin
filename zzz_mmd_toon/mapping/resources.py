"""解析 Unity 材质导出 JSON 并精确查找对应的本地贴图引用（纯 Python，无 Blender 依赖）。

扫描过程完整保留所有 JSON 身份（含无贴图与多状态变体）；`resolve_catalog` 优先验证
显式贴图名，仅在唯一可证时允许同族结构贴图推断，不跨文件猜解 Unity 指针 ID。
"""

from __future__ import annotations

import json
import math
import os
import posixpath
import re
from collections.abc import Mapping
from pathlib import Path


IMAGE_EXTS = frozenset({
    ".png", ".tga", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".dds",
    ".webp", ".exr", ".hdr",
})


def preview_backface_culling(md, role):
    """Audited Goo/5.3 preview raster state; not Unity/game pass equivalence."""
    if role in {'eye', 'mouth', 'face_decal', 'eyebrow', 'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'fx'}:
        return False
    cull, double = md.get('_Cull'), md.get('_DoubleSided')
    return (cull == 2) or not (double == 1 or cull == 0)


def native_preview_culling(source, detached_culling, *, preserve_source_texture=False):
    """Final source raster coverage, or None if native evidence is unavailable."""
    old = getattr(source, 'use_backface_culling', None)
    double = getattr(getattr(source, 'mmd_material', None), 'is_double_sided', None)
    if old is True or double is False:
        return True
    if old is not False or double is not True:
        return None
    if preserve_source_texture:
        return False
    return bool(detached_culling) if isinstance(detached_culling, bool) else None


class MaterialFormatError(ValueError):
    """A JSON file cannot be interpreted without dropping material data."""


class AmbiguousTextureError(ValueError):
    """A texture reference has more than one possible indexed file."""

    def __init__(self, reference: str, candidates):
        self.reference = reference
        self.candidates = tuple(sorted(set(candidates), key=lambda p: (p.casefold(), p)))
        super().__init__(
            f"Ambiguous texture reference {reference!r}: " + "; ".join(self.candidates)
        )


def _directory(root) -> Path:
    if root is None or not os.fspath(root):
        raise ValueError("A non-empty resource directory is required")
    path = Path(root).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(str(path))
    if not path.is_dir():
        raise NotADirectoryError(str(path))
    return path


def normalize_root(root) -> str:
    """Return an absolute resource root, accepting its Materials directory too.

    Missing paths and non-directories raise FileNotFoundError and
    NotADirectoryError respectively; an empty path raises ValueError. No global
    configuration or character-specific local paths are consulted.
    """
    path = _directory(root)
    return str(path.parent if path.name.casefold() == "materials" else path)


def discover_resource_roots(root, *, max_depth=4):
    """枚举含 Materials 与 Textures 的外观目录，跳过贴图库内部和目录链接。"""
    pending = [(Path(normalize_root(root)), 0)]
    found = []
    while pending:
        path, depth = pending.pop()
        children = [p for p in path.iterdir() if p.is_dir() and not p.is_symlink()
                    and not getattr(p, 'is_junction', lambda: False)()]
        names = {p.name.casefold() for p in children}
        if {'materials', 'textures'} <= names:
            found.append(str(path))
        elif depth < max_depth:
            pending.extend((p, depth + 1) for p in children if p.name.casefold() not in {'materials', 'textures'})
    return sorted(found, key=str.casefold)


def _pairs(value, label: str) -> dict:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        result = dict(value)
    elif isinstance(value, (list, tuple)):
        result = {}
        for item in value:
            if isinstance(item, Mapping):
                if "Key" in item and "Value" in item:
                    key, entry = item["Key"], item["Value"]
                elif "first" in item and "second" in item:
                    key, entry = item["first"], item["second"]
                else:
                    raise MaterialFormatError(f"{label}: unsupported property pair {item!r}")
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                key, entry = item
            else:
                raise MaterialFormatError(f"{label}: unsupported property pair {item!r}")
            if not isinstance(key, str):
                raise MaterialFormatError(f"{label}: property names must be strings")
            if key in result:
                raise MaterialFormatError(f"{label}: duplicate property {key!r}")
            result[key] = entry
    else:
        raise MaterialFormatError(f"{label}: expected a property dictionary or pair list")
    if any(not isinstance(key, str) for key in result):
        raise MaterialFormatError(f"{label}: property names must be strings")
    return result


def _number(value, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise MaterialFormatError(f"{label}: invalid numeric value {value!r}") from exc
    if not math.isfinite(result):
        raise MaterialFormatError(f"{label}: non-finite numeric value {value!r}")
    return result


def _rgba(value, label: str) -> tuple[float, float, float, float]:
    if isinstance(value, Mapping) and all(k in value for k in ("r", "g", "b")):
        components = (value["r"], value["g"], value["b"], value.get("a", 1.0))
    elif isinstance(value, (list, tuple)) and len(value) in (3, 4):
        components = tuple(value) + ((1.0,) if len(value) == 3 else ())
    else:
        raise MaterialFormatError(f"{label}: expected RGB(A) colour components")
    # Unity also stores packed data vectors in m_Colors. Do not gamma or clamp.
    return tuple(_number(v, label) for v in components)


def _is_flat_material_json(data) -> bool:
    """判定是否为 HoyoToon 新版扁平材质 JSON（顶层 floats/colors/vectors/textures）。"""
    if not isinstance(data, Mapping):
        return False
    has_payload = any(k in data for k in ("floats", "colors", "vectors", "textures"))
    if not has_payload:
        return False
    shader = data.get("shader")
    return isinstance(shader, (str, Mapping)) or ("floats" in data and "textures" in data)


def _xy(value, default: tuple[float, float], label: str) -> dict:
    if value is None:
        return {"X": default[0], "Y": default[1]}
    if isinstance(value, Mapping) and ("X" in value or "x" in value) and ("Y" in value or "y" in value):
        x = value["X"] if "X" in value else value["x"]
        y = value["Y"] if "Y" in value else value["y"]
        return {"X": _number(x, label), "Y": _number(y, label)}
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return {"X": _number(value[0], label), "Y": _number(value[1], label)}
    raise MaterialFormatError(f"{label}: expected 2D vector (tiling/offset)")


class MaterialData:
    """One material JSON, including its exact raw fields and texture metadata.

    Before catalogue resolution, ``textures`` retains the compatible property ->
    explicit Name interface. ``references`` also keeps non-null references with
    no Name; their FileID/PathID values are never coerced or interpreted. ``raw``
    and ``texenvs`` retain null entries, scale/offset and all original metadata.
    ``resolve_catalog`` validates ``textures`` and adds per-property ``resolution``
    (method, path and evidence) or ``unresolved`` (raw reference, candidates,
    optional and reason). Callers can supply independently verified overrides.
    Floats and colours are parsed but never gamma-converted or range-clamped.
    ``get`` intentionally queries scalar/colour shader parameters, not textures.
    Malformed data raises MaterialFormatError rather than silently losing a
    material or parameter during preflight.
    """

    def __init__(self, path):
        self.path = str(Path(path).expanduser().resolve())
        try:
            with open(self.path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise MaterialFormatError(f"{self.path}: invalid material JSON: {exc}") from exc
        self.raw = data
        self.stem = Path(self.path).stem
        prefix = self.path + ": "
        if not isinstance(data, dict):
            raise MaterialFormatError(f"{self.path}: not a Unity material JSON")
        if "m_SavedProperties" not in data:
            if _is_flat_material_json(data):
                self._init_flat(data, prefix)
                return
            raise MaterialFormatError(f"{self.path}: not a Unity material JSON")
        props = data["m_SavedProperties"]
        if props is None:
            props = {}
        if not isinstance(props, Mapping):
            raise MaterialFormatError(f"{self.path}: m_SavedProperties must be a dictionary")
        self.name = data.get("m_Name") or self.stem
        shader = data.get("m_Shader")
        self.shader = shader.get("Name", "") if isinstance(shader, Mapping) else ""
        self.floats = {
            key: _number(value, prefix + key)
            for key, value in _pairs(props.get("m_Floats"), prefix + "m_Floats").items()
        }
        self.colors = {
            key: _rgba(value, prefix + key)
            for key, value in _pairs(props.get("m_Colors"), prefix + "m_Colors").items()
        }
        self.texenvs = _pairs(props.get("m_TexEnvs"), prefix + "m_TexEnvs")
        self.textures = {}
        self.references = {}
        self.resolution = {}
        self.unresolved = {}
        for key, env in self.texenvs.items():
            if env is None:
                continue
            if not isinstance(env, Mapping):
                raise MaterialFormatError(f"{prefix}{key}: texture environment must be a dictionary")
            texture = env.get("m_Texture")
            if texture is None:
                continue
            if not isinstance(texture, Mapping):
                raise MaterialFormatError(f"{prefix}{key}: m_Texture must be a dictionary")
            name = texture.get("Name", "")
            if name is None:
                name = ""
            if not isinstance(name, str):
                raise MaterialFormatError(f"{prefix}{key}: texture Name must be a string")
            # An explicit null flag is authoritative. Older exports without it
            # can express a null pointer as FileID=PathID=0. Do not turn those
            # placeholders into requested textures; retain them in texenvs/raw.
            has_pointer = any(texture.get(field) not in (None, "", 0, "0")
                              for field in ("m_FileID", "m_PathID"))
            non_null = not texture.get("IsNull", False) and (
                bool(name) or has_pointer or texture.get("IsNull") is False)
            if non_null:
                self.references[key] = dict(texture)
                if name:
                    self.textures[key] = name
                else:
                    self.unresolved[key] = {
                        "raw": dict(texture), "candidates": [], "optional": True,
                        "state": "missing",
                        "reason": "non-null texture reference has no Name",
                    }

    def _init_flat(self, data: Mapping, prefix: str) -> None:
        """解析 HoyoToon 新版扁平材质 JSON（floats/colors/vectors/textures 列表格式）。"""
        raw_name = data.get("name")
        self.name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else self.stem
        shader = data.get("shader")
        if isinstance(shader, Mapping):
            self.shader = str(shader.get("Name", "") or "")
        elif isinstance(shader, str):
            self.shader = shader
        else:
            self.shader = ""
        self.floats = {
            key: _number(value, prefix + key)
            for key, value in _pairs(data.get("floats"), prefix + "floats").items()
        }
        self.colors = {
            key: _rgba(value, prefix + key)
            for key, value in _pairs(data.get("colors"), prefix + "colors").items()
        }
        for key, value in _pairs(data.get("vectors"), prefix + "vectors").items():
            # 与 Unity m_Colors 语义对齐：同名颜色优先保留 colors 原值。
            if key not in self.colors:
                self.colors[key] = _rgba(value, prefix + key)
        self.texenvs = {}
        self.textures = {}
        self.references = {}
        self.resolution = {}
        self.unresolved = {}
        raw_textures = data.get("textures")
        if raw_textures is None:
            return
        if not isinstance(raw_textures, (list, tuple)):
            raise MaterialFormatError(f"{prefix}textures must be a list of slot entries")
        for entry in raw_textures:
            if not isinstance(entry, Mapping):
                raise MaterialFormatError(f"{prefix}textures entry must be a dictionary")
            slot = entry.get("slot")
            if not isinstance(slot, str) or not slot.strip():
                raise MaterialFormatError(f"{prefix}textures entry missing non-empty string 'slot'")
            slot = slot.strip()
            if slot in self.texenvs:
                raise MaterialFormatError(f"{prefix}duplicate texture slot {slot!r}")
            name = entry.get("name")
            if name is not None and not isinstance(name, str):
                raise MaterialFormatError(f"{prefix}{slot}: texture name must be a string")
            file_ref = entry.get("file")
            if file_ref is not None and not isinstance(file_ref, str):
                raise MaterialFormatError(f"{prefix}{slot}: texture file must be a string")
            name = (name or "").strip()
            file_ref = (file_ref or "").strip()
            scale = _xy(entry.get("tiling"), (1.0, 1.0), prefix + slot + ".tiling")
            offset = _xy(entry.get("offset"), (0.0, 0.0), prefix + slot + ".offset")
            is_empty = bool(entry.get("empty")) or (not name and not file_ref)
            if is_empty:
                m_texture = {"Name": "", "IsNull": True}
                self.texenvs[slot] = {"m_Texture": m_texture, "m_Scale": scale, "m_Offset": offset}
                continue
            tex_name = name or Path(file_ref).stem
            m_texture = {"Name": tex_name, "IsNull": False}
            if file_ref:
                m_texture["File"] = file_ref
            self.texenvs[slot] = {"m_Texture": m_texture, "m_Scale": scale, "m_Offset": offset}
            self.references[slot] = dict(m_texture)
            self.textures[slot] = tex_name

    def get(self, key, default=None):
        if key in self.floats:
            return self.floats[key]
        if key in self.colors:
            return self.colors[key]
        return default

    @property
    def main_tex(self) -> str:
        """Convenience only; it must never be used to merge material identities."""
        return self.textures.get("_MainTex", "")


def _walk_files(path: Path):
    # os.walk does not follow directory symlinks and has deterministic ordering.
    def fail(error):
        raise error

    for directory, dirs, names in os.walk(path, followlinks=False, onerror=fail):
        dirs.sort(key=lambda s: (s.casefold(), s))
        for name in sorted(names, key=lambda s: (s.casefold(), s)):
            file = Path(directory) / name
            if file.is_file():
                yield file


USER_MAPPING_FILE = 'zzz_mapping.json'   # user_mapping.FILE; user decisions, not a Unity material


def _material_json_files(path):
    return sorted((p for p in _walk_files(path)
                   if p.suffix.casefold() == '.json' and p.name.casefold() != USER_MAPPING_FILE),
                  key=lambda p: (str(p).casefold(), str(p)))


def scan_materials(root) -> list[MaterialData]:
    """Catalogue every material JSON recursively, without MainTex/state filters.

    Duplicate stems are kept as distinct entries. The material-building caller
    must reject stem ambiguity rather than choosing a first entry. Any malformed
    JSON is an explicit MaterialFormatError (including its path); scans never
    silently present a partial catalogue as complete.
    """
    path = Path(normalize_root(root))
    files = _material_json_files(path)
    return [MaterialData(path) for path in files]


def validate_role_textures(material, index, role):
    """Side-effect-free role contract; call before any Blender preparation."""
    required = set() if role == 'eye_shadow' else {'_MainTex'}
    if role in {'body', 'hair', 'wing', 'stocking'}:
        required.update(('_LightTex', '_OtherDataTex', '_OtherDataTex2'))
    elif role == 'face':
        required.add('_LightTex')
    result = {}
    for key in sorted(required):
        ref = material.textures.get(key)
        if not ref:
            raise MaterialFormatError(f'{material.stem}: required texture property {key} is empty')
        path = index.find(ref)
        if not path or not Path(path).is_file():
            raise FileNotFoundError(f'{material.stem} {key}: {ref}')
        result[key] = path
    return result


def _reference_key(name: str) -> str:
    return posixpath.normpath(name.replace("\\", "/")).casefold()


class TextureIndex:
    """Resolve exact case-insensitive names, never silently first-match a file.

    ``find`` accepts an exact file stem, exact filename (with extension), or an
    explicitly indexed relative/absolute path. A name with an extension never
    falls back to another extension, and path references never degrade to a
    basename search. ``#123`` suffixes and alternate atlas names are not stripped.
    Missing/empty references return None; duplicate candidates raise
    AmbiguousTextureError, even if their bytes happen to be identical.
    """

    def __init__(self):
        self._roots = set()
        self._by_stem = {}
        self._by_filename = {}
        self._by_path = {}

    @staticmethod
    def _add(table, key: str, path: str):
        table.setdefault(key, set()).add(path)

    def add_dir(self, root):
        path = Path(normalize_root(root))
        root_key = os.path.normcase(str(path))
        if root_key in self._roots:
            return
        self._roots.add(root_key)
        for file in _walk_files(path):
            if file.suffix.casefold() not in IMAGE_EXTS:
                continue
            absolute = str(file.resolve())
            self._add(self._by_stem, file.stem.casefold(), absolute)
            self._add(self._by_filename, file.name.casefold(), absolute)
            self._add(self._by_path, _reference_key(absolute), absolute)
            self._add(self._by_path, _reference_key(file.relative_to(path).as_posix()), absolute)

    def find(self, name):
        if name is None or name == "":
            return None
        if not isinstance(name, str):
            raise TypeError("Texture reference must be a string or None")
        key = _reference_key(name)
        if "/" in name.replace("\\", "/") or ":" in name:
            candidates = self._by_path.get(key, set())
        elif Path(name).suffix.casefold() in IMAGE_EXTS:
            candidates = self._by_filename.get(key, set())
        else:
            candidates = self._by_stem.get(key, set())
        if len(candidates) > 1:
            raise AmbiguousTextureError(name, candidates)
        return next(iter(candidates)) if candidates else None


_CHANNELS = {
    "_MainTex": "d", "_LightTex": "n",
    "_OtherDataTex": "m", "_OtherDataTex2": "a",
}
_ATLAS_ROLES = frozenset({"body", "hair", "wing"})
_FACE_ROLES = frozenset({"face", "eye", "eyebrow"})


def _tokens(name: str) -> list[str]:
    # Only structural words are used below. Character/name prefixes are never
    # compared, ranked, whitelisted or used to break a candidate tie.
    spaced = re.sub(r"([a-z])([A-Z])", r"\1_\2", name)
    return re.findall(r"[^\W_]+", spaced.casefold())


def _role_token(token):
    match = re.fullmatch(r"(body|hair|wing|face|eye|eyes|eyebrow|eyebrows)(\d*)", token)
    if not match:
        return None
    role, number = match.groups()
    return {"eyes": "eye", "eyebrows": "eyebrow"}.get(role, role), number


def _family_number(tail):
    if not tail or tail == ["map"]:
        return ""
    joined = "".join(tail)
    match = re.fullmatch(r"(?:map)?(\d+)", joined)
    return match.group(1) if match else None


def _material_family(stem):
    tokens = _tokens(stem)
    while tokens and tokens[-1] in {"ui", "t"}:
        tokens.pop()
    if tokens[-2:] == ["hair", "shadow"] or tokens[-1:] == ["hairshadow"]:
        return "hair_shadow", ""
    # A role must be the structural suffix, not a word hidden in the arbitrary
    # character prefix. Unknown suffixes intentionally need caller evidence.
    for i in range(len(tokens) - 1, -1, -1):
        parsed = _role_token(tokens[i])
        if parsed:
            role, attached_number = parsed
            number = _family_number(tokens[i + 1:])
            if number is not None and not (attached_number and number):
                return role, attached_number or number
            return "", ""
    return "", ""


def _texture_family(path):
    tokens = _tokens(Path(path).stem)
    if not tokens or tokens[-1] not in _CHANNELS.values():
        return None
    channel = tokens.pop()
    for i in range(len(tokens) - 1, -1, -1):
        parsed = _role_token(tokens[i])
        if parsed and parsed[0] in _ATLAS_ROLES:
            role, attached_number = parsed
            number = _family_number(tokens[i + 1:])
            if number is not None and not (attached_number and number):
                return role, attached_number or number, tuple(tokens), channel
            return None
    return None


def _required_properties(role):
    if role == "hair_shadow":
        return set()
    required = {"_MainTex"} if role else set()
    if role in _ATLAS_ROLES:
        required.update(_CHANNELS)
    elif role == "face":
        required.add("_LightTex")
    return required


def _family_candidates(role, number, images):
    """Return channels only after selecting one whole atlas family.

    Different character prefixes, numbered atlases, duplicate extensions and
    duplicate files are not ranked away. An unnumbered material needs exactly
    one family of its role; Body_1 needs exactly one Body_Map1 family.
    """
    families = {}
    for path in images:
        parsed = _texture_family(path)
        if parsed is None:
            continue
        texture_role, texture_number, family, channel = parsed
        if texture_role != role or (number and texture_number != number):
            continue
        families.setdefault(family, {}).setdefault(channel, []).append(path)
    if len(families) == 1:
        channels = next(iter(families.values()))
        return {prop: sorted(channels.get(channel, []), key=lambda p: (p.casefold(), p))
                for prop, channel in _CHANNELS.items()}, True
    # Preserve every channel candidate for diagnostics even when a single
    # channel happens to have only one file in an otherwise ambiguous family.
    return {prop: sorted({path for channels in families.values()
                          for path in channels.get(channel, [])},
                         key=lambda p: (p.casefold(), p))
            for prop, channel in _CHANNELS.items()}, False


def _is_face_diffuse(path):
    tokens = _tokens(Path(path).stem)
    return bool(tokens and tokens[-1] == "d" and any(
        parsed and parsed[0] == "face" for parsed in map(_role_token, tokens[:-1])))


def _is_face_lightmap(path):
    tokens = _tokens(Path(path).stem)
    return bool(tokens and tokens[-1] == "lightmap" and "face" in tokens[:-1])


def _unresolved_state(name, candidates, reason):
    """Classify an unresolved texture reference into missing / ambiguous / outside."""
    if candidates and ("ambiguous" in reason or len(candidates) > 1):
        return "ambiguous"
    if isinstance(name, str) and name:
        normalized = name.replace("\\", "/")
        parts = Path(normalized).parts
        if ":" in name or os.path.isabs(name) or ".." in parts:
            return "outside"
    return "missing"


def summarize_switches(md) -> dict:
    """Summarize key Unity material switches for diagnostics and sidebar display."""
    if md is None:
        return {}
    return {
        "emission": float(md.get("_Emission", 0.0) or 0.0) > 0.5,
        "use_matcap_mask": float(md.get("_UseMatCapMask", 0.0) or 0.0) > 0.5,
        "matcap": float(md.get("_MatCap", 0.0) or 0.0) > 0.5,
        "overlay": float(md.get("_UseOverlayTex", 0.0) or 0.0) > 0.5,
        "alpha_clip": float(md.get("_AlphaClip", 0.0) or 0.0) > 0.5,
        "double_sided": float(md.get("_DoubleSided", 0.0) or 0.0) > 0.5,
        "additive": float(md.get("_DstBlend", 0.0) or 0.0) == 1.0,
        "alpha_blend": float(md.get("_DstBlend", 0.0) or 0.0) == 10.0,
        "cull": md.get("_Cull"),
    }


def _builtin_assets_dir() -> Path:
    file_path = globals().get("__file__")
    if file_path:
        here = Path(os.path.abspath(file_path)).parent
        for base in (here, here.parent):
            candidate = base / "assets"
            if candidate.is_dir():
                return candidate
        return here.parent / "assets"
    return Path(os.path.abspath(".")) / "zzz_mmd_toon" / "assets"


def _builtin_face_sdf_dir() -> Path:
    return _builtin_assets_dir() / "face_sdf"


BUILTIN_FACE_SDF_DIR = _builtin_face_sdf_dir()

BUILTIN_FACE_SDF_MAP = {
    "BUILTIN_FEMALE_01": "Female_Face_Lightmap.png",
    "BUILTIN_FEMALE_02": "Female_Face_Lightmap_02.png",
    "BUILTIN_FEMALE_03": "Female_Face_Lightmap_03.png",
    "BUILTIN_MALE_01": "Male_Face_01_Lightmap.png",
}

BUILTIN_FACE_SDF_BY_PATHID = {
    "-5674503330485877568": "Female_Face_Lightmap.png",
    "6820996180836908343": "Female_Face_Lightmap_02.png",
    "5130697274677093675": "Female_Face_Lightmap_03.png",
    "-308020157019319713": "Male_Face_01_Lightmap.png",
}

BUILTIN_FACE_SDF_BY_NAME = {
    Path(filename).stem.casefold(): filename
    for filename in BUILTIN_FACE_SDF_MAP.values()
}

BUILTIN_FACE_SDF_ITEMS = (
    ("AUTO", "自动（目录优先 → 内置公共 → 数学兜底）", "优先使用角色目录自有脸部光照图；缺失时按 PathID/名称自动匹配内置 4 张通用 SDF，否则启用数学自适应 SDF"),
    ("BUILTIN_FEMALE_01", "内置：女脸 01 (Female_Face_Lightmap)", "绝大多数常规女角色通用脸部 SDF"),
    ("BUILTIN_FEMALE_02", "内置：女脸 02 (Female_Face_Lightmap_02)", "挽昼 / 爱丽丝 / 叶瞬光 / 维琳娜等新女角色通用脸部 SDF"),
    ("BUILTIN_FEMALE_03", "内置：女脸 03 (Female_Face_Lightmap_03)", "阿莉亚等无腮颊高光女脸通用脸部 SDF"),
    ("BUILTIN_MALE_01", "内置：男脸 01 (Male_Face_01_Lightmap)", "哲 / 浅羽悠真 / 赛斯等常规男角色通用脸部 SDF"),
    ("CUSTOM_SDF", "自定义外部 SDF 贴图...", "手动选择本地文件夹中的专用 *_Face_N / Lightmap 贴图"),
    ("MATH_SDF", "纯数学自适应 SDF", "按当前模型鼻尖/UV 对称锚点实时生成 512×512 数学 SDF"),
)


def builtin_face_sdf_path(key_or_name: str) -> str | None:
    """Resolve a built-in common face SDF key or filename to an existing absolute file path."""
    if not key_or_name:
        return None
    filename = BUILTIN_FACE_SDF_MAP.get(key_or_name)
    if filename is None:
        stem = Path(str(key_or_name)).stem.casefold()
        filename = BUILTIN_FACE_SDF_BY_NAME.get(stem)
    if not filename:
        return None
    candidate = _builtin_face_sdf_dir() / filename
    return os.path.abspath(str(candidate)) if os.path.isfile(str(candidate)) else None


def is_builtin_face_sdf_path(path_str: str) -> bool:
    if not path_str:
        return False
    try:
        root = os.path.abspath(str(_builtin_face_sdf_dir()))
        target = os.path.abspath(str(path_str))
        return os.path.commonpath([root, target]) == root
    except (OSError, ValueError):
        return False


def match_builtin_face_sdf(md) -> tuple[str, str] | None:
    """Match an unresolved missing _LightTex on a Face JSON to one of the 4 built-in common SDFs."""
    if md is None or md.textures.get("_LightTex"):
        return None
    unres = getattr(md, "unresolved", {}).get("_LightTex")
    if not unres or unres.get("state") != "missing":
        return None
    raw = unres.get("raw")
    if not isinstance(raw, Mapping) or raw.get("IsNull"):
        return None
    name = str(raw.get("Name") or "").strip()
    filename = None
    if name:
        filename = BUILTIN_FACE_SDF_BY_NAME.get(Path(name).stem.casefold())
    if filename is None:
        pid = str(raw.get("m_PathID") or "").strip()
        if pid:
            filename = BUILTIN_FACE_SDF_BY_PATHID.get(pid)
    if not filename:
        return None
    resolved = builtin_face_sdf_path(filename)
    return (filename, resolved) if resolved else None


def _builtin_matcap_dir() -> Path:
    return _builtin_assets_dir() / "matcap"


BUILTIN_MATCAP_FILES = (
    "Eff_MatCap_019.png",
    "Eff_MatCap_021.png",
    "Eff_MatCap_007.png",
    "Eff_MatCap_073.png",
    "Eff_MatCap_008.png",
    "Eff_MatCap_015.png",
    "Eff_MatCap_011.png",
    "Eff_MatCap_017.png",
    "Eff_MatCap_076.png",
    "Eff_MatCap_091.png",
    "Eff_Matcap_047.png",
    "Eff_MatCap_027.png",
    "Eff_Matcap_092.png",
    "Eff_Matcap_Evelyn_WhiskeyGlass_1.png",
    "Eff_Matcap_Socks.png",
    "Eff_MatCap_025.png",
)

BUILTIN_MATCAP_BY_NAME = {
    Path(filename).stem.casefold(): filename
    for filename in BUILTIN_MATCAP_FILES
}

# Verified PathID -> MatCap texture stem table extracted from public ZZZ material JSONs.
BUILTIN_MATCAP_PATHID_TO_NAME = {
    "-9210044349981751440": "Eff_Matcap_013",
    "-9139840526936460063": "Eff_MatCap_007",
    "-8683120108575057794": "Eff_MatCap_024",
    "-8391511006433586623": "Eff_MatCap_086",
    "-8079687462892883805": "Eff_MatCap_073",
    "-7959568241069339596": "Eff_Matcap_008_LKJ_01",
    "-7930673654048135894": "Eff_Matcap_Socks",
    "-7846648603291362723": "Eff_Matcap_115",
    "-7678717654992888628": "Eff_MatCap_008",
    "-7464919444498292492": "Eff_Matcap_Astra_CD_2",
    "-7446707839501496766": "Eff_MatCap_070",
    "-7363430256326924047": "Eff_MatCap_123",
    "-7150787070401145643": "Eff_MatCap_114",
    "-6831393057048828346": "Eff_Matcap_Evelyn_WhiskeyGlass_1",
    "-6671080245060238265": "Eff_MatCap_083",
    "-6288871294678231805": "Eff_MatCap_088",
    "-6060030495293548076": "Eff_MatCap_130",
    "-5876784973782858201": "Eff_MatCap_022",
    "-5793241402776479037": "Eff_MatCap_094",
    "-5565160426017248319": "Eff_MatCap_055",
    "-5544129343047420842": "Eff_MatCap_075",
    "-5533260265061183506": "Eff_Matcap_024",
    "-4926364038638048260": "Eff_Matcap_Socks_03",
    "-4224729707994380884": "Eff_MatCap_velvet",
    "-3832790743405947456": "Eff_Matcap_048",
    "-3766882959853808715": "Eff_MatCap_018",
    "-3545312217997439605": "Eff_MatCap_111",
    "-3307708530414959994": "Eff_MatCap_110",
    "-3113290863941044053": "Eff_MatCap_132",
    "-3082684948099966786": "Eff_MatCap_012",
    "-2951340479511718222": "Lisa_Body_Map2_L1",
    "-2808193902864644482": "Eff_Matcap_024_LCZ_01",
    "-2645346064420857429": "Eff_MatCap_065",
    "-2631863074879831005": "Eff_MatCap_120",
    "-2596880062655487083": "Eff_Matcap_113",
    "-2512730985974338271": "Eff_MatCap_010",
    "-2442566214372779580": "Eff_MatCap_032",
    "-2401745554373494259": "Eff_Matcap_025",
    "-2336078008897924406": "Eff_MatCap_121",
    "-2045655533643086977": "Eff_MatCap_117",
    "-1991949760160049426": "Eff_Matcap_Socks_02",
    "-1905775757536543166": "Eff_Matcap_030",
    "-1844215945874150848": "Eff_MatCap_Gem",
    "-1508176666011561485": "Eff_MatCap_036",
    "-1395624149432377793": "Eff_Matcap_Evelyn_WhiskeyGlass_2",
    "-1138129440449688410": "Eff_MatCap_079",
    "-1079992987382249967": "Eff_MatCap_133",
    "-1047774796858764165": "Eff_MatCap_037",
    "-898259903725221387": "Eff_Matcap_Socks_05",
    "-881182303108686858": "Eff_MatCap_031",
    "-807226201400800218": "Eff_MatCap_019",
    "-678875104846557557": "Eff_MatCap_107",
    "-634089452115796837": "Eff_Matcap_Socks3",
    "-518665291754815211": "Eff_Matcap_116",
    "-480544809479531370": "Eff_MatCap_056",
    "-75756483562472139": "Eff_MatCap_027",
    "-568194216987135": "Eff_MatCap_011",
    "135499068365944479": "Eff_MatCap_091",
    "401316003920725743": "Eff_MatCap_077",
    "870431852457944231": "Eff_Matcap_053",
    "1080638537639467625": "Eff_MatCap_067",
    "1354572958919583123": "Eff_MatCap_072",
    "1614834203788729912": "Eff_Matcap_112",
    "1765768915451478408": "Eff_MatCap_042",
    "1816016582586421663": "Eff_MatCap_069",
    "2015017380376013716": "Eff_MatCap_017",
    "2033788112341941385": "Eff_MatCap_009",
    "2100934680594587838": "Eff_MatCap_006",
    "2116223978354177842": "Eff_MatCap_035",
    "2340870008103923877": "Eff_MatCap_014",
    "3181683028415705271": "Eff_MatCap_016",
    "3933624682994064574": "Eff_MatCap_076",
    "4116637714984099291": "Eff_Matcap_092",
    "4127287382076127225": "Eff_MatCap_128",
    "4167596324974870070": "Eff_Matcap_084",
    "4329574449981000485": "Eff_Matcap_023",
    "4844335398482970539": "Eff_MatCap_043",
    "4900357752851687881": "Eff_MatCap_078",
    "4998396159724532131": "Eff_MatCap_Energy_02",
    "5075943231653877846": "Eff_MatCap_021",
    "5205582738583653381": "Eff_Matcap_125",
    "5549579014844164039": "Eff_MatCap_068",
    "5791334174536911501": "Eff_MatCap_095",
    "6032497980576422551": "Eff_Matcap_047",
    "6285005219538785104": "Eff_MatCap_093",
    "6646911102084445715": "Eff_MatCap_023",
    "6796178217959605680": "Eff_MatCap_058",
    "6871833968061393380": "Eff_Matcap_Socks_04",
    "6894367795418630357": "Eff_MatCap_066",
    "7242848265258663059": "Eff_Matcap_084_ZZT_01",
    "7811725049412072707": "Longinus_Body_L",
    "7851498213615731761": "Eff_MatCap_063",
    "8059599322407548330": "Eff_MatCap_052",
    "8554990209093855154": "Eff_MatCap_074",
    "8701155339201645536": "Eff_MatCap_001",
    "8726959170845774053": "Eff_MatCap_096",
    "8750549301166402607": "Eff_MatCap_102",
    "8962693156294342515": "Eff_Matcap_Astra_CD_1",
    "9218523422233139444": "Eff_MatCap_015",
}


def builtin_matcap_path(name_or_filename: str) -> str | None:
    """Resolve a MatCap stem or filename to a bundled public MatCap PNG path."""
    if not name_or_filename:
        return None
    stem = Path(str(name_or_filename)).stem.casefold()
    filename = BUILTIN_MATCAP_BY_NAME.get(stem)
    if not filename:
        return None
    candidate = _builtin_matcap_dir() / filename
    return os.path.abspath(str(candidate)) if os.path.isfile(str(candidate)) else None


def is_builtin_matcap_path(path_str: str) -> bool:
    if not path_str:
        return False
    try:
        root = os.path.abspath(str(_builtin_matcap_dir()))
        target = os.path.abspath(str(path_str))
        return os.path.commonpath([root, target]) == root
    except (OSError, ValueError):
        return False


def match_builtin_matcap(md, prop: str, texture_index=None) -> tuple[str, str, str] | None:
    """Resolve an unnamed or missing _MatCapTex* slot via local PathID->Name or bundled MatCaps."""
    if md is None or not prop or md.textures.get(prop):
        return None
    unres = getattr(md, "unresolved", {}).get(prop)
    if not unres:
        return None
    raw = unres.get("raw")
    if not isinstance(raw, Mapping) or raw.get("IsNull"):
        return None
    name = str(raw.get("Name") or "").strip()
    stem = Path(name).stem if name else ""
    if not stem:
        pid = str(raw.get("m_PathID") or "").strip()
        if pid:
            stem = BUILTIN_MATCAP_PATHID_TO_NAME.get(pid, "")
    if not stem:
        return None
    if texture_index is not None:
        try:
            local_hit = texture_index.find(stem)
        except AmbiguousTextureError:
            local_hit = None
        if local_hit and Path(str(local_hit)).is_file():
            return (stem, os.path.abspath(str(local_hit)), "local_pathid")
    bundled = builtin_matcap_path(stem)
    if bundled:
        return (stem, bundled, "builtin")
    return None


def _inference_candidates(prop, role, number, images, atlas):
    if role in _ATLAS_ROLES and prop in _CHANNELS:
        channels, unique_family = atlas
        return channels.get(prop, []), unique_family, f"{role} atlas family {number or '(unnumbered)'}"
    if role in _FACE_ROLES and prop == "_MainTex":
        return [p for p in images if _is_face_diffuse(p)], True, "Face diffuse family"
    if role == "face" and prop == "_LightTex":
        # This is a generic exported asset name, not a character table. Other
        # face maps and multiple copies require explicit/caller evidence.
        # Male/Female and numbered variants (Male_Face_01_Lightmap ...) share one
        # token pattern; more than one match stays ambiguous (never ranked).
        return [p for p in images if _is_face_lightmap(p)], True, "Face lightmap"
    if "matcap" in prop.casefold():
        # Even a lone image cannot identify several differently numbered
        # unnamed MatCap properties. Never assign one by numeric order/ID.
        return [p for p in images if "matcap" in Path(p).stem.casefold()], False, "unnamed MatCap binding"
    return [], False, "no supported structural family"


def resolve_catalog(root) -> dict:
    """Resolve a resource catalogue without Blender or image decoding.

    The result always has ``materials``, ``index``, ``warnings`` and ``errors``.
    Binding failures do not drop material entries: callers may provide PMX pixel
    atlas evidence or explicitly disable unresolved optional MatCaps. Only exact
    names and unique role/atlas families are accepted. Pointer IDs are preserved
    verbatim for diagnostics, never decoded or matched across material files.
    ``scan_materials`` remains the original strict parser-only API.
    """
    index = TextureIndex()
    result = {"materials": [], "index": index, "warnings": [], "errors": []}
    try:
        path = Path(normalize_root(root))
        index.add_dir(path)
        files = _material_json_files(path)
    except (OSError, ValueError) as exc:
        result["errors"].append(f"Resource catalogue: {exc}")
        return result
    images = sorted({p for paths in index._by_stem.values() for p in paths},
                    key=lambda p: (p.casefold(), p))
    for file in files:
        try:
            material = MaterialData(file)
        except (OSError, MaterialFormatError) as exc:
            result["errors"].append(str(exc))
            continue
        result["materials"].append(material)
        role, number = _material_family(material.stem)
        required = _required_properties(role)
        # Unknown material roles still owe their explicitly requested main map.
        if "_MainTex" in material.references:
            required.add("_MainTex")
        atlas = _family_candidates(role, number, images) if role in _ATLAS_ROLES else ({}, False)
        material.textures = {}
        material.resolution = {}
        material.unresolved = {}
        for prop in sorted(set(material.references) | required):
            raw = material.references.get(prop)
            if raw is None:
                env = material.texenvs.get(prop)
                raw = env.get("m_Texture") if isinstance(env, Mapping) else None
            # Only a retained non-null reference can supply a Name. A null
            # environment may still carry a stale Name in its diagnostic raw.
            name = raw.get("Name") if prop in material.references else None
            optional = prop not in required
            candidates = []
            if name:
                # A present but broken/ambiguous explicit name is never silently
                # replaced with a different inferred atlas.
                file_ref = raw.get("File") if isinstance(raw, Mapping) else None
                file_ref = file_ref.strip() if isinstance(file_ref, str) and file_ref.strip() else ""
                try:
                    resolved = index.find(name)
                    used_ref = name
                    if not resolved and file_ref:
                        resolved = index.find(file_ref)
                        if resolved:
                            used_ref = file_ref
                except AmbiguousTextureError as exc:
                    candidates = list(exc.candidates)
                    reason = "explicit Name is ambiguous"
                else:
                    if resolved:
                        material.textures[prop] = used_ref
                        material.resolution[prop] = {
                            "method": "explicit", "path": resolved, "reference": used_ref,
                        }
                        continue
                    reason = "explicit Name was not found in the texture index"
            elif prop not in material.references:
                reason = "required texture reference is null or absent"
            else:
                candidates, unique_family, family = _inference_candidates(
                    prop, role, number, images, atlas)
                if unique_family and len(candidates) == 1:
                    resolved = candidates[0]
                    material.textures[prop] = resolved
                    material.resolution[prop] = {
                        "method": "inferred", "path": resolved, "family": family,
                        "evidence": "unique structural role/family tokens",
                    }
                    result["warnings"].append(
                        f"{material.stem} {prop}: inferred {family} -> {resolved}")
                    continue
                if "matcap" in prop.casefold():
                    reason = "unnamed MatCap has no verified property binding; disable it or provide an override"
                elif candidates:
                    reason = "structural texture family is ambiguous"
                else:
                    reason = f"no candidate for {family}"
            material.unresolved[prop] = {
                "raw": dict(raw) if isinstance(raw, Mapping) else raw,
                "candidates": candidates, "optional": optional,
                "state": _unresolved_state(name, candidates, reason),
                "reason": reason,
            }
            severity = "warnings" if optional else "errors"
            detail = f"; candidates: {'; '.join(candidates)}" if candidates else ""
            result[severity].append(
                f"{material.stem} {prop}: {reason}{detail} [{material.path}]")
    return result
