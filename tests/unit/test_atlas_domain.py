"""Atlas-domain role inference regressions.

Run from the repository root with::

    python -B -m unittest discover -s tests/unit -p test_atlas_domain.py

Plain Python: the resource catalog and the JSON matcher are replaced by
in-memory doubles. Covers the rule that a slot with no name evidence borrows the
domain of the atlas its own albedo almost duplicates (Norma's "扣" slot), the
Face-atlas sharing rule that turns a second Face user into a face_decal, and the
"do not guess" boundaries.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_PACKAGE = "zzz_mmd_toon"
_SOURCE = Path(__file__).resolve().parents[2] / "zzz_mmd_toon"
if _PACKAGE not in sys.modules:
    _pkg = types.ModuleType(_PACKAGE)
    _pkg.__path__ = [str(_SOURCE)]
    sys.modules[_PACKAGE] = _pkg
if (_PACKAGE + ".mapping") not in sys.modules:
    _mpkg = types.ModuleType(_PACKAGE + ".mapping")
    _mpkg.__path__ = [str(_SOURCE / "mapping")]
    sys.modules[_PACKAGE + ".mapping"] = _mpkg
    setattr(sys.modules[_PACKAGE], "mapping", _mpkg)
from zzz_mmd_toon.mapping import auto_mapping as mapping  # noqa: E402

FACE = "D:/res/Textures/Norma_Face_D.png"
BODY = "D:/res/Textures/Norma_Body_Map1_D.png"
SHADOW = "D:/res/Textures/HairShadow_D.png"
STALE = "精确数据绑定证据不足：默认保留MMD原材质（可在映射表手动选择JSON）；详见binding_evidence"


class Entry:
    def __init__(self, stem, main):
        self.stem = stem
        self.textures = {"_MainTex": main}


class Index:
    def find(self, ref):
        return ref


class FakeMaterial:
    def __init__(self, name):
        self.name = name


ENTRIES = [
    Entry("MAT_Norma_Face_UI", FACE),
    Entry("MAT_Norma_Eye_UI", FACE),
    Entry("MAT_Norma_Eyebrows_UI", FACE),
    Entry("MAT_Norma_Body_1_UI", BODY),
    Entry("MAT_Norma_Body_FX_L_UI", BODY),
    Entry("MAT_HairShadow_UI", SHADOW),
]


def make_row(**overrides):
    data = {
        "slot": 2, "name": "扣", "stem": "", "role": "body",
        "role_evidence": "default-unconstrained",
        "preserve_source_texture": False, "keep_original": True,
        "evidence": [], "warnings": [STALE],
        "unresolved_reason": "无法唯一关联材质JSON/atlas/state",
        "atlas_candidates": [{"distance": 0.00066, "path": FACE}],
        "outline": 0.38,
    }
    data.update(overrides)
    return data


class AtlasDomainLookupTest(unittest.TestCase):
    def test_shared_face_atlas_resolves_to_face(self):
        """Face 图集同时被 face/eye/eyebrow 使用，主域必须是 face。"""
        self.assertEqual(mapping._atlas_domain(FACE, ENTRIES, Index()), "face")

    def test_shared_body_fx_atlas_prefers_body(self):
        self.assertEqual(mapping._atlas_domain(BODY, ENTRIES, Index()), "body")

    def test_hair_shadow_is_not_a_domain(self):
        self.assertEqual(mapping._atlas_domain(SHADOW, ENTRIES, Index()), "")

    def test_unknown_atlas_returns_empty(self):
        self.assertEqual(mapping._atlas_domain("D:/res/Textures/Nope_D.png", ENTRIES, Index()), "")


class AtlasDomainBindingTest(unittest.TestCase):
    def run_domain(self, rows, *, compatible=True, seen=None):
        mats = [FakeMaterial(row["name"]) for row in rows]
        messages = ["%02d %s: %s" % (row["slot"], row["name"], row["unresolved_reason"])
                    for row in rows if not row["stem"]]
        errors = list(messages)
        slot_errors = list(messages)

        def find_compatible(mat, role, atlas, entries, index, target, cache, base, binding):
            if seen is not None:
                seen.append((role, atlas))
            if compatible:
                target["stem"] = "MAT_BORROWED"

        with patch.object(mapping, "_base_image", lambda mat: "SRC"), \
                patch.object(mapping, "_find_compatible_jsons", find_compatible):
            mapping._resolve_atlas_domain(rows, mats, ENTRIES, Index(), {}, errors, slot_errors)
        return errors, slot_errors

    def test_buckle_borrows_face_domain_as_decal(self):
        rows = [make_row(slot=0, name="颜", role="face", stem="MAT_Norma_Face_UI",
                         role_evidence="name-token", atlas_candidates=[], outline=.30),
                make_row()]
        seen = []
        errors, slot_errors = self.run_domain(rows, seen=seen)
        row = rows[1]
        self.assertEqual(seen, [("face_decal", FACE)])
        self.assertEqual(row["stem"], "MAT_BORROWED")
        self.assertEqual(row["role"], "face_decal")
        self.assertEqual(row["role_evidence"], "atlas-domain")
        self.assertFalse(row["keep_original"])
        self.assertTrue(row["preserve_source_texture"])
        self.assertEqual(row["confidence"], .80)
        self.assertEqual(row["outline"], 0.)
        self.assertNotIn("unresolved_reason", row)
        self.assertNotIn(STALE, row["warnings"])
        self.assertTrue(any("按贴图来源反推" in warning for warning in row["warnings"]))
        self.assertTrue(any("\u56fe\u96c6\u8bed\u4e49\u57df" in item for item in row["evidence"]))
        self.assertEqual(errors, [])
        self.assertEqual(slot_errors, [])

    def test_without_a_face_owner_the_domain_keeps_face(self):
        rows = [make_row()]
        self.run_domain(rows)
        self.assertEqual(rows[0]["role"], "face")
        self.assertEqual(rows[0]["outline"], .30)

    def test_name_evidence_is_never_overridden(self):
        rows = [make_row(role_evidence="name-token")]
        self.run_domain(rows)
        self.assertEqual(rows[0]["stem"], "")
        self.assertTrue(rows[0]["keep_original"])
        self.assertEqual(rows[0]["role"], "body")

    def test_distant_atlas_is_not_domain_evidence(self):
        rows = [make_row(atlas_candidates=[{"distance": 0.05, "path": FACE}])]
        self.run_domain(rows)
        self.assertEqual(rows[0]["stem"], "")
        self.assertTrue(rows[0]["keep_original"])

    def test_missing_compatible_json_keeps_native_material(self):
        rows = [make_row()]
        errors, slot_errors = self.run_domain(rows, compatible=False)
        row = rows[0]
        self.assertEqual(row["stem"], "")
        self.assertTrue(row["keep_original"])
        self.assertEqual(row["role"], "body")
        self.assertIn(STALE, row["warnings"])
        self.assertEqual(errors, ["02 扣: 无法唯一关联材质JSON/atlas/state"])

    def test_already_resolved_rows_are_skipped(self):
        rows = [make_row(stem="MAT_Norma_Face_UI", keep_original=False)]
        self.run_domain(rows, seen=[])
        self.assertEqual(rows[0]["stem"], "MAT_Norma_Face_UI")


if __name__ == "__main__":
    unittest.main()
