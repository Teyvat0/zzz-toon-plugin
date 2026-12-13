# SPDX-License-Identifier: GPL-3.0-or-later
import json
import unittest

from zzz_mmd_toon.core import characters as registry


class ObjectMap:
    def __init__(self, *objects):
        self.objects = list(objects)

    def __iter__(self):
        return iter(self.objects)

    def get(self, name):
        return next((obj for obj in self.objects if obj.name == name), None)


class Root(dict):
    mmd_type = 'ROOT'
    type = 'EMPTY'

    def __init__(self, name, owner):
        super().__init__(zzz_run=json.dumps({'version': '0.8.40', 'owner': owner}),
                         zzz_phase='configured_saved')
        self.name = name

    def as_pointer(self):
        return id(self)

    __eq__ = object.__eq__


class Scene(dict):
    def __init__(self, *roots):
        super().__init__()
        self.objects = ObjectMap(*roots)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.owners = ['a'*32, 'b'*32, 'c'*32]
        self.roots = [Root(f'Role {index}', owner) for index, owner in enumerate(self.owners)]
        self.members = [registry.Character(owner, root, owner, 1) for owner, root in zip(self.owners, self.roots)]
        self.scene = Scene(*self.roots)

    def test_legacy_read_never_adds_membership_or_changes_root(self):
        self.scene['zzz_owner'] = self.owners[0]
        self.scene['zzz_run'] = self.roots[0]['zzz_run']
        before = dict(self.scene), dict(self.roots[0])
        member, = registry.list_characters(self.scene)
        self.assertEqual(member.root, self.roots[0])
        self.assertFalse(member.error)
        self.assertEqual(before, (dict(self.scene), dict(member.root)))

    def test_saved_reference_follows_name_and_does_not_derive_member_from_order(self):
        registry.commit_members(self.scene, self.members)
        self.roots[2].name = 'Renamed'
        self.scene.objects.objects.reverse()
        self.assertEqual(registry.resolve_character(self.scene, self.owners[2]).label, 'Renamed')
        self.assertEqual([member.char_id for member in registry.list_characters(self.scene)], self.owners)

    def test_missing_member_is_explicit_and_other_member_still_resolves(self):
        registry.commit_members(self.scene, self.members)
        self.scene.objects.objects.remove(self.roots[1])
        self.assertTrue(registry.list_characters(self.scene)[1].error)
        with self.assertRaisesRegex(ValueError, '缺失'):
            registry.resolve_character(self.scene, self.owners[1])
        self.assertIs(registry.resolve_character(self.scene, self.owners[0]).root, self.roots[0])

    def test_duplicate_identity_is_rejected_before_any_write(self):
        with self.assertRaises(ValueError):
            registry.commit_members(self.scene, (self.members[0], self.members[0]))
        self.assertEqual(dict(self.scene), {})
        self.assertNotIn('zzz_char_id', self.roots[0])

    def test_remove_middle_updates_active_without_rotating_shared_owner(self):
        registry.commit_members(self.scene, self.members, active=self.owners[1])
        self.scene['zzz_owner'] = self.owners[0]
        stable = self.scene[registry.SCENE_ID]
        registry.commit_members(self.scene, (self.members[0], self.members[2]))
        self.assertEqual(self.scene[registry.SCENE_ID], stable)
        self.assertEqual(registry.active_owner(self.scene), self.owners[0])
        self.assertIsNone(self.scene.get('zzz_member_root_' + self.owners[1]))
        self.assertEqual(self.scene['zzz_owner'], self.owners[0])
