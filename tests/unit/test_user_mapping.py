import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# user_mapping is pure python; import it without triggering the bpy-dependent package __init__.
pkg = types.ModuleType('zzz_mmd_toon')
pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
sys.modules.setdefault('zzz_mmd_toon', pkg)
from zzz_mmd_toon.mapping import user_mapping  # noqa: E402


def row(slot, name, stem='', keep=False):
    return {'slot': slot, 'name': name, 'stem': stem, 'keep_original': keep, 'warnings': [], 'evidence': [],
            'texture_overrides': {}, 'effect_policy': 'MME_DUPLICATE_OFF', 'archive': True,
            'choices': [{'stem': 'A', 'texture_overrides': {'_MainTex': 'x.png'}, 'same_role': True},
                        {'stem': 'B', 'texture_overrides': {}, 'same_role': False}]}


def plan(rows, directory):
    return {'rows': rows, 'material_names': [r['name'] for r in rows], 'resource_dir': str(directory), 'warnings': [],
            'slot_errors': ['%02d %s 无法唯一关联' % (r['slot'], r['name']) for r in rows if not r['stem']],
            'errors': ['%02d %s 无法唯一关联' % (r['slot'], r['name']) for r in rows if not r['stem']],
            'summary': {'mapped': 0, 'unresolved': 0}}


class UserMappingTests(unittest.TestCase):
    def test_choose_requires_offered_stem(self):
        r = row(1, 'm', keep=True)
        with self.assertRaises(RuntimeError):
            user_mapping.choose(r, 'Z')
        user_mapping.choose(r, 'A')
        self.assertEqual((r['stem'], r['keep_original'], r['user_selected']), ('A', False, True))
        self.assertEqual(r['texture_overrides'], {'_MainTex': 'x.png'})
        self.assertTrue(any('用户手动' in w for w in r['warnings']))

    def test_keep_clears_stem_and_effect_policy(self):
        r = row(1, 'm', stem='A')
        user_mapping.keep(r)
        self.assertEqual((r['stem'], r['keep_original'], r['archive']), ('', True, False))
        self.assertNotIn('effect_policy', r)

    def test_save_and_reapply_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(0, 'a', keep=True), row(1, 'b', keep=True), row(2, 'c', stem='A')]
            user_mapping.choose(rows[0], 'A')
            user_mapping.keep(rows[1])
            names = {r['slot']: r['name'] for r in rows}
            user_mapping.save(d, rows, names)
            self.assertEqual(json.loads((Path(d) / user_mapping.FILE).read_text(encoding='utf-8'))['schema'], user_mapping.SCHEMA)
            fresh = [row(0, 'a', keep=True), row(1, 'b', keep=True), row(2, 'c', stem='A')]
            p = plan(fresh, d)
            user_mapping.apply_saved(p)
            self.assertEqual(fresh[0]['stem'], 'A')
            self.assertTrue(fresh[1]['keep_original'])
            self.assertEqual(p['slot_errors'], [])
            self.assertEqual(p['errors'], [])

    def test_renamed_material_is_ignored_with_warning(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(0, 'a', keep=True)]
            user_mapping.choose(rows[0], 'A')
            user_mapping.save(d, rows, {0: 'a'})
            fresh = [row(0, 'other', keep=True)]
            p = plan(fresh, d)
            user_mapping.apply_saved(p)
            self.assertEqual(fresh[0]['stem'], '')
            self.assertTrue(any('不再适用' in w for w in p['warnings']))
            self.assertEqual(len(p['errors']), 1)

    def test_invalid_file_is_reported_not_trusted(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / user_mapping.FILE).write_text('{"schema":"x"}', encoding='utf-8')
            p = plan([row(0, 'a', keep=True)], d)
            user_mapping.apply_saved(p)
            self.assertTrue(any('格式' in w for w in p['warnings']))
            self.assertEqual(p['rows'][0]['stem'], '')

    def test_transparency_choice_roundtrips_and_auto_is_not_saved(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(0, 'a', stem='A'), row(1, 'b', stem='A'), row(2, 'c', stem='A')]
            rows[0]['transparency'] = 'ON'
            rows[1]['transparency'] = 'OFF'
            rows[2]['transparency'] = 'AUTO'
            user_mapping.save(d, rows, {0: 'a', 1: 'b', 2: 'c'})
            saved = json.loads((Path(d) / user_mapping.FILE).read_text(encoding='utf-8'))['slots']
            self.assertEqual([s['slot'] for s in saved], [0, 1])
            fresh = [row(0, 'a', stem='A'), row(1, 'b', stem='A'), row(2, 'c', stem='A')]
            user_mapping.apply_saved(plan(fresh, d))
            self.assertEqual([r.get('transparency') for r in fresh], ['ON', 'OFF', None])

    def test_save_does_not_freeze_unmapped_or_cull_only_rows(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(0, 'mapped', stem='A'), row(1, 'unmapped', keep=True), row(2, 'cull_only', keep=True)]
            rows[2]['cull'] = 'OFF'
            user_mapping.choose(rows[0], 'A')
            names = {r['slot']: r['name'] for r in rows}
            user_mapping.save(d, rows, names)
            saved = json.loads((Path(d) / user_mapping.FILE).read_text(encoding='utf-8'))
            slots = {item['slot']: item for item in saved['slots']}
            self.assertIn(0, slots)
            self.assertNotIn(1, slots)
            self.assertIn(2, slots)
            self.assertFalse(slots[2]['keep_original'])

            fresh = [row(0, 'mapped', keep=True), row(1, 'unmapped', keep=True), row(2, 'cull_only', keep=True)]
            p = plan(fresh, d)
            user_mapping.apply_saved(p)
            self.assertEqual(fresh[0]['stem'], 'A')
            self.assertFalse(fresh[1].get('user_selected'))
            self.assertEqual(fresh[2]['cull'], 'OFF')
            self.assertFalse(fresh[2].get('user_selected'))

    def test_slot_100_plus_errors_cleared_on_apply(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [row(i, f'm{i}', stem='A') for i in range(106)]
            rows[105] = row(105, 'm105', keep=True)
            user_mapping.choose(rows[105], 'A')
            names = {r['slot']: r['name'] for r in rows}
            user_mapping.save(d, rows, names)
            fresh = [row(i, f'm{i}', stem='A') for i in range(106)]
            fresh[105] = row(105, 'm105', keep=True)
            p = plan(fresh, d)
            user_mapping.apply_saved(p)
            self.assertEqual(p['slot_errors'], [])
            self.assertEqual(p['errors'], [])

    def test_bad_records_are_atomic_and_first_valid_duplicate_wins(self):
        from copy import deepcopy
        with tempfile.TemporaryDirectory() as d:
            fresh = [row(0, 'same', stem='A'), row(1, 'same', stem='A'), row(2, 'valid', stem='A')]
            unaffected = deepcopy(fresh[1])
            records = [
                {'slot': 0, 'name': 'same', 'cull': 'ON'},
                {'slot': 0, 'name': 'same', 'cull': 'OFF'},
                {'slot': True, 'name': 'same', 'cull': 'ON'},
                {'slot': 1.0, 'name': 'same', 'cull': 'ON'},
                {'slot': -2, 'name': 'same', 'cull': 'ON'},
                {'slot': 8, 'name': 'same', 'cull': 'ON'},
                None,
                {'slot': 1, 'name': 'same', 'stem': 'deleted', 'cull': 'ON'},
                {'slot': 1, 'name': 'same', 'cull': 'ON', 'special_surface': 'TYPO'},
                {'slot': 2, 'name': 'valid', 'transparency': 'ON'},
            ]
            (Path(d) / user_mapping.FILE).write_text(
                json.dumps({'schema': user_mapping.SCHEMA, 'slots': records}), encoding='utf-8')
            result = user_mapping.apply_saved(plan(fresh, d))
            self.assertEqual(fresh[0]['cull'], 'ON')
            self.assertEqual(fresh[1], unaffected)
            self.assertEqual(fresh[2]['transparency'], 'ON')
            self.assertEqual(sum('已忽略第' in msg for msg in result['warnings']), 8)
            self.assertIn('2 个槽', result['warnings'][-1])

    def test_special_surface_roundtrip_keeps_automatic_stem_unlocked(self):
        with tempfile.TemporaryDirectory() as d:
            for option in ('FLOW', 'LEATHER', 'CLOTH_BACK', 'GLASS', 'MATCAP_ROLL', 'NONE'):
                record = dict(row(0, 'a', stem='A'), special_surface=option, cull='OFF')
                user_mapping.save(d, [record], ['a'])
                saved = user_mapping.load(d)['slots'][0]
                self.assertNotIn('stem', saved)
                self.assertEqual(saved.get('special_surface', 'NONE'), option)
                fresh = row(0, 'a', stem='B')
                user_mapping.apply_saved(plan([fresh], d))
                self.assertEqual(fresh['stem'], 'B')
                self.assertEqual(fresh['cull'], 'OFF')
                self.assertEqual(fresh.get('special_surface', 'NONE'), option)

    def test_save_empty_directory_is_noop(self):
        rows = [row(0, 'a', stem='A')]
        rows[0]['cull'] = 'OFF'
        self.assertEqual(user_mapping.save('', rows, {0: 'a'}), '')
        self.assertEqual(user_mapping.save('   ', rows, {0: 'a'}), '')


if __name__ == '__main__':
    unittest.main()
