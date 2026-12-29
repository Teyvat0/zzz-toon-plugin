# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for core.update_check (GitHub primary + mirror fallback + async safety)."""
import threading
import time
import unittest
from unittest.mock import patch

from zzz_mmd_toon.core import update_check


class TestUpdateCheck(unittest.TestCase):
    def setUp(self):
        update_check.reset()

    def tearDown(self):
        update_check.reset()

    def test_parse_stable_version(self):
        self.assertEqual(update_check.parse_stable_version('v0.9.1'), (0, 9, 1))
        self.assertEqual(update_check.parse_stable_version('0.10.2'), (0, 10, 2))
        self.assertIsNone(update_check.parse_stable_version('v1.0.0-rc1'))
        self.assertIsNone(update_check.parse_stable_version('v0.9.0-beta.2'))
        self.assertIsNone(update_check.parse_stable_version('latest'))
        self.assertIsNone(update_check.parse_stable_version(None))

    def test_safe_release_url_blocks_foreign_domain(self):
        good = 'https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.9.1'
        self.assertEqual(update_check.safe_release_url(good, 'v0.9.1'), good)
        evil = 'https://evil.example.com/download.exe'
        self.assertEqual(update_check.safe_release_url(evil, '0.9.1'), good)
        self.assertEqual(
            update_check.safe_release_url(evil, ''),
            'https://github.com/Teyvat0/zzz-toon-plugin/releases/latest',
        )

    def test_hotfix_version(self):
        def fetch(*_args):
            return {'tag_name': 'v0.9.4.1'}

        self.assertEqual(update_check.parse_stable_version('v0.9.4.1'), (0, 9, 4, 1))
        self.assertIsNone(update_check.parse_stable_version('v0.9.4.1-rc1'))
        self.assertEqual(update_check.check_latest((0, 9, 4), fetcher=fetch)['status'], 'update_available')
        self.assertEqual(update_check.check_latest((0, 9, 4, 1), fetcher=fetch)['status'], 'up_to_date')
        self.assertEqual(update_check.check_latest((0, 9, 5), fetcher=fetch)['status'], 'up_to_date')
        self.assertEqual(update_check.current_version(), update_check._manifest_version())

    def test_github_primary_update_available_without_calling_mirror(self):
        called = []

        def fake_fetch(url, timeout):
            called.append((url, timeout))
            return {
                'tag_name': 'v0.9.1',
                'html_url': 'https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.9.1',
                'draft': False,
                'prerelease': False,
            }

        res = update_check.check_latest((0, 9, 0), timeout=3.0, fetcher=fake_fetch)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], update_check.GITHUB_LATEST_API)
        self.assertEqual(res['status'], 'update_available')
        self.assertEqual(res['latest'], '0.9.1')
        self.assertEqual(res['source'], 'GitHub')

    def test_github_primary_up_to_date(self):
        def fake_fetch(url, _timeout):
            return {
                'tag_name': 'v0.9.0',
                'html_url': 'https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.9.0',
                'draft': False,
                'prerelease': False,
            }

        res = update_check.check_latest((0, 9, 0), fetcher=fake_fetch)
        self.assertEqual(res['status'], 'up_to_date')
        self.assertEqual(res['source'], 'GitHub')

    def test_timeout_falls_back_to_mirror_and_picks_highest_stable(self):
        called = []

        def fake_fetch(url, _timeout):
            called.append(url)
            if url == update_check.GITHUB_LATEST_API:
                raise TimeoutError('github timed out')
            self.assertEqual(url, update_check.MIRROR_PACKAGES_API)
            return {
                'type': 'gh',
                'name': update_check.REPO,
                'versions': [
                    {'version': '0.8.40'},
                    {'version': '1.0.0-rc1'},
                    {'version': '0.9.2'},
                    {'version': '0.9.1'},
                ],
            }

        res = update_check.check_latest((0, 9, 0), fetcher=fake_fetch)
        self.assertEqual(called, [update_check.GITHUB_LATEST_API, update_check.MIRROR_PACKAGES_API])
        self.assertEqual(res['status'], 'update_available')
        self.assertEqual(res['latest'], '0.9.2')
        self.assertEqual(res['source'], '镜像源')
        self.assertEqual(res['url'], 'https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.9.2')

    def test_both_github_and_mirror_fail_gracefully(self):
        called = []

        def fake_fetch(url, _timeout):
            called.append(url)
            raise OSError('network unreachable')

        res = update_check.check_latest((0, 9, 0), fetcher=fake_fetch)
        self.assertEqual(called, [update_check.GITHUB_LATEST_API, update_check.MIRROR_PACKAGES_API])
        self.assertEqual(res['status'], 'error')
        self.assertEqual(res['latest'], '')

    def test_extension_mode_without_bl_info_reads_manifest(self):
        with patch.object(update_check, '_addon_package', return_value='bl_ext.user_default.missing_bl_info'):
            ver = update_check.current_version()
            self.assertGreater(ver, (0, 0, 0))
            self.assertEqual(ver, update_check._manifest_version())

    def test_zero_local_version_never_reports_false_update(self):
        res = update_check.check_latest((0, 0, 0), fetcher=lambda *_a: self.fail('should not fetch'))
        self.assertEqual(res['status'], 'error')

    def test_async_start_check_and_reset_invalidation(self):
        gate = threading.Event()
        entered = threading.Event()

        def slow_fetch(url, _timeout):
            entered.set()
            gate.wait(2.0)
            return {
                'tag_name': 'v0.9.9',
                'html_url': 'https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.9.9',
                'draft': False,
                'prerelease': False,
            }

        with patch.object(update_check, '_allow_online', return_value=True), \
             patch.object(update_check, 'current_version', return_value=(0, 9, 0)):
            self.assertTrue(update_check.start_check(manual=True, fetcher=slow_fetch))
            self.assertTrue(entered.wait(1.0))
            # Unregistering / resetting while worker is in-flight must drop stale result.
            update_check.reset()
            gate.set()
            time.sleep(0.05)
            self.assertEqual(update_check.get_state()['status'], 'idle')

            # Normal async completion updates state and dismiss works.
            gate.clear()
            entered.clear()
            gate.set()
            self.assertTrue(update_check.start_check(manual=True, fetcher=slow_fetch))
            for _ in range(40):
                if update_check.get_state()['status'] == 'update_available':
                    break
                time.sleep(0.02)
            st = update_check.get_state()
            self.assertEqual(st['status'], 'update_available')
            self.assertEqual(st['latest'], '0.9.9')
            self.assertFalse(st['dismissed'])
            update_check.dismiss()
            self.assertTrue(update_check.get_state()['dismissed'])


if __name__ == '__main__':
    unittest.main()
