"""UV fallback admission and candidate-decode cache regressions.

Run from the repository root with::

    python -B -m unittest discover -s tests/unit -p test_uv_fallback.py

Plain Python: no Blender, no image decoder, no add-on registration. The texture
sampler is replaced by an in-memory double, so these assertions cover the
admission rules and the owner bookkeeping in _resolve_uv_fallback only, not the
pixel comparison itself (see tests/blender for that path).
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


class FakePixels:
    """Stands in for the decoded RGBA array; the cache only reads nbytes."""

    def __init__(self, name, nbytes=4096):
        self.name = name
        self.nbytes = nbytes


class FakeMaterial:
    def __init__(self, name="mat0"):
        self.name = name

    def as_pointer(self):
        return id(self)


def make_row(**overrides):
    data = {
        "slot": 0, "name": "body", "stem": "", "role": "body",
        "preserve_source_texture": False, "keep_original": True,
        "evidence": [], "warnings": [],
        "unresolved_reason": "unresolved",
        "atlas_path": "",
    }
    data.update(overrides)
    return data


class Sampler:
    """In-memory double of zzz_mmd_toon.mapping.texture_fingerprint."""

    def __init__(self, points=((0.25, 0.5),), border=(), ranked=None):
        self.points = list(points)
        self.border = list(border)
        self.ranked = ranked or {"method": "UV_NONE", "accepted": False}
        self.slot_calls = 0
        self.rank_calls = 0
        self.decoded = []
        self.ranked_paths = []

    def slot_samples(self, meshes, material):
        self.slot_calls += 1
        return self.points, self.border

    def read_rgba(self, image):
        self.decoded.append(image)
        return FakePixels(str(image))

    def rank(self, points, border, source, candidates, read_mask=None):
        self.rank_calls += 1
        # The real implementation consumes the generator lazily; keep that contract.
        decoded = [(path, pixels) for path, pixels in candidates]
        self.ranked_paths.append([path for path, _ in decoded])
        return dict(self.ranked)


class UvFallbackAdmissionTest(unittest.TestCase):
    def run_fallback(self, rows, sampler, paths, *, compatible=True, errors=None, slot_errors=None):
        mats = [FakeMaterial(row["name"]) for row in rows]
        loaded = {path: path for path in paths}
        errors = list(errors or [])
        slot_errors = list(slot_errors or [])
        seen = []

        def find_compatible(mat, role, atlas, entries, index, target, cache, base, binding):
            seen.append((mat.name, atlas))
            if compatible:
                target["stem"] = "MAT_%s" % role.upper()

        with patch.object(mapping.texture_fingerprint, "np", object()), \
                patch.object(mapping.texture_fingerprint, "slot_samples", sampler.slot_samples), \
                patch.object(mapping.texture_fingerprint, "read_rgba", sampler.read_rgba), \
                patch.object(mapping.texture_fingerprint, "rank", sampler.rank), \
                patch.object(mapping, "_base_image", lambda mat: "SRC:" + mat.name), \
                patch.object(mapping, "_find_compatible_jsons", find_compatible):
            mapping._resolve_uv_fallback(
                rows, mats, [object()], [], {}, loaded, {}, errors, slot_errors)
        return seen, errors, slot_errors

    def test_atlas_candidate_still_reaches_uv_matching(self):
        """A slot with a guessed atlas but no JSON must still be compared."""
        row = make_row(atlas_path="D:/res/Textures/Face_D.png")
        sampler = Sampler(ranked={"method": "UV_PIXEL", "path": "D:/res/Textures/Body_D.png",
                                  "score": 0.01, "gap": 0.05, "accepted": True})
        message = "00 body: unresolved"
        seen, errors, slot_errors = self.run_fallback(
            [row], sampler, ["a.png", "b.png"], errors=[message], slot_errors=[message])
        self.assertEqual(sampler.slot_calls, 1)
        self.assertEqual(sampler.rank_calls, 1)
        self.assertEqual(seen and seen[0][1], "D:/res/Textures/Body_D.png")
        self.assertEqual(row["stem"], "MAT_BODY")
        self.assertFalse(row["keep_original"])
        self.assertTrue(row["preserve_source_texture"])
        self.assertEqual(row["atlas_path"], "D:/res/Textures/Body_D.png")
        self.assertNotIn("unresolved_reason", row)
        # 绑定成功后该槽不再作为"未解决"报错，诊断面板只显示 UV 证据。
        self.assertEqual(errors, [])
        self.assertEqual(slot_errors, [])

    def test_resolved_and_preserved_slots_are_skipped(self):
        rows = [make_row(name="ok", stem="MAT_OK"),
                make_row(name="src", preserve_source_texture=True)]
        sampler = Sampler()
        self.run_fallback(rows, sampler, ["a.png", "b.png"])
        self.assertEqual(sampler.slot_calls, 0)
        self.assertEqual(sampler.rank_calls, 0)
        self.assertNotIn("uv_match", rows[0])

    def test_non_source_roles_are_skipped(self):
        row = make_row(name="face", role="face")
        sampler = Sampler()
        self.run_fallback([row], sampler, ["a.png", "b.png"])
        self.assertEqual(sampler.slot_calls, 0)
        self.assertNotIn("uv_match", row)

    def test_candidate_count_window(self):
        row = make_row()
        sampler = Sampler()
        self.run_fallback([row], sampler, ["only.png"])
        self.assertEqual(row["uv_match"], {"method": "UV_SKIPPED", "count": 1})
        self.assertEqual(sampler.rank_calls, 0)

    def test_boundary_only_evidence_is_recorded_but_not_applied(self):
        row = make_row()
        sampler = Sampler(ranked={"method": "UV_BOUNDARY", "path": "b.png",
                                  "score": 0.2, "gap": 0.1, "accepted": False})
        self.run_fallback([row], sampler, ["a.png", "b.png"])
        self.assertEqual(row["uv_match"]["method"], "UV_BOUNDARY")
        self.assertTrue(row["keep_original"])
        self.assertEqual(row["stem"], "")

    def test_no_compatible_json_keeps_native_material(self):
        row = make_row()
        sampler = Sampler(ranked={"method": "UV_PIXEL", "path": "b.png",
                                  "score": 0.01, "gap": 0.05, "accepted": True})
        errors = ["00 body: unresolved"]
        seen, errors, slot_errors = self.run_fallback(
            [row], sampler, ["a.png", "b.png"], compatible=False,
            errors=errors, slot_errors=list(errors))
        self.assertEqual(row["stem"], "")
        self.assertTrue(row["keep_original"])
        self.assertFalse(row["uv_match"]["accepted"])
        self.assertEqual(row["uv_match"]["reason"], "NO_COMPATIBLE_JSON")
        self.assertEqual(errors, ["00 body: unresolved"])

    def test_candidates_are_decoded_once_per_scan(self):
        """Two qualifying slots must not re-decode the same candidate textures."""
        rows = [make_row(name="a"), make_row(name="b", slot=1)]
        sampler = Sampler(ranked={"method": "UV_NONE", "accepted": False})
        self.run_fallback(rows, sampler, ["x.png", "y.png", "z.png"])
        candidate_reads = [image for image in sampler.decoded if not str(image).startswith("SRC:")]
        self.assertEqual(len(candidate_reads), 3, sampler.decoded)
        self.assertEqual(len(set(candidate_reads)), 3)

    def test_empty_slot_records_no_uv_entry(self):
        row = make_row()
        sampler = Sampler(points=(), border=())
        self.run_fallback([row], sampler, ["a.png", "b.png"])
        self.assertNotIn("uv_match", row)
        self.assertEqual(sampler.rank_calls, 0)


if __name__ == "__main__":
    unittest.main()
