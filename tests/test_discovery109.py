import base64
import json
import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))

from engine.xbox_cloud import discovery
from engine.xbox_cloud.common import (MINECRAFT_PFN, MINECRAFT_SCID,
                                     ToolError, require_minecraft,
                                     target_metadata)


class FakeBroker:
    state = {'xuid': '123', 'gamertag': 'Tester'}

    def __init__(self, titles):
        self.titles = titles

    def exchange(self, request):
        body = json.dumps({'titles': self.titles}).encode()
        return {'status': 200, 'body_base64': base64.b64encode(body).decode()}


OTHER = {'titleId': 111, 'name': 'Other Game',
         'detail': {'packageFamilyName': 'Other.Game_abc123'}}
MC_TITLE_ONLY = {'titleId': 1828326430, 'name': 'Minecraft',
                 'displayImage': 'https://example.com/mc.png'}
MC_SCID_ONLY = {'titleId': 999, 'name': 'Minecraft',
                'scid': {'serviceConfigId': MINECRAFT_SCID}}
MC_PFN_ONLY = {'titleId': 888, 'name': 'Minecraft',
               'detail': {'packageFamilyName': MINECRAFT_PFN}}


class Discovery109(unittest.TestCase):
    def test_all_titles_listed_minecraft_first(self):
        games, seen = discovery.discover_with_diagnostics(
            FakeBroker([OTHER, MC_TITLE_ONLY]))
        self.assertEqual([g['name'] for g in games],
                         ['Minecraft', 'Other Game'])
        self.assertTrue(games[0]['minecraft'] and games[0]['ready'])
        self.assertEqual(games[0]['icon'], 'https://example.com/mc.png')
        self.assertFalse(games[1]['minecraft'] or games[1]['ready'])
        self.assertEqual(len(seen), 2)

    def test_any_identifier_matches(self):
        for entry in (MC_TITLE_ONLY, MC_SCID_ONLY, MC_PFN_ONLY):
            games, _ = discovery.discover_with_diagnostics(FakeBroker([entry]))
            self.assertTrue(games[0]['ready'], entry)
            target = games[0]['target']
            self.assertEqual(target['title_id'], '1828326430')
            self.assertTrue(target['scid'].endswith('6cfa0c1e'))
            self.assertTrue(target['pfn'].startswith('Microsoft.Minecraft'))

    def test_no_match_diagnostics(self):
        games, seen = discovery.discover_with_diagnostics(FakeBroker([OTHER]))
        self.assertFalse(any(g['ready'] for g in games))
        detail = discovery.diagnostics_detail(seen)
        self.assertIn('Other Game (111)', detail)

    def test_guard_rejects_other(self):
        with self.assertRaises(ToolError):
            require_minecraft({'title_id': '111', 'scid': 'x', 'pfn': 'Other.Game_abc'})
        with self.assertRaises(ToolError):
            target_metadata(OTHER | {'scid': 'not-a-uuid'})

    def test_nested_metadata(self):
        target = target_metadata(
            {'titleId': 1828326430, 'name': 'Minecraft',
             'detail': {'packageFamilyName': MINECRAFT_PFN},
             'scid': {'serviceConfigId': MINECRAFT_SCID}})
        self.assertEqual(target['pfn'], MINECRAFT_PFN)
        self.assertEqual(target['scid'], MINECRAFT_SCID)


if __name__ == '__main__':
    unittest.main()


class AutoSelect1054(unittest.TestCase):
    """1.0.55: confident Minecraft match skips the game picker."""

    def select(self, titles):
        games, _ = discovery.discover_with_diagnostics(FakeBroker(titles))
        return games, discovery.auto_select(games)

    def test_exact_title_id_auto_selects(self):
        games, (index, reason) = self.select([OTHER, MC_TITLE_ONLY])
        self.assertEqual(games[index]['name'], 'Minecraft')
        self.assertIn('title_id', reason)
        self.assertEqual(games[index]['match'], ['title_id'])

    def test_missing_title_id_pfn_match_auto_selects(self):
        entry = {'name': 'Minecraft',
                 'detail': {'packageFamilyName': MINECRAFT_PFN}}
        games, (index, reason) = self.select([OTHER, entry])
        self.assertIsNotNone(index)
        self.assertIn('pfn', reason)
        self.assertEqual(games[index]['target']['title_id'],
                         '1828326430')

    def test_scid_only_auto_selects(self):
        _games, (index, reason) = self.select([OTHER, MC_SCID_ONLY])
        self.assertIsNotNone(index)
        self.assertIn('scid', reason)

    def test_no_match_shows_list_with_reason(self):
        _games, (index, reason) = self.select([OTHER])
        self.assertIsNone(index)
        self.assertIn('1828326430', reason)
        self.assertIn('every title is shown', reason)

    def test_name_alone_never_matches(self):
        entry = {'titleId': 555, 'name': 'Minecraft'}
        _games, (index, _reason) = self.select([entry])
        self.assertIsNone(index)

    def test_multiple_distinct_candidates_ambiguous(self):
        other_mc = {'name': 'Minecraft Preview',
                    'detail': {'packageFamilyName':
                               'Microsoft.MinecraftPreview_8wekyb3d8bbwe'}}
        _games, (index, reason) = self.select([MC_TITLE_ONLY, other_mc])
        self.assertIsNone(index)
        self.assertIn('different Minecraft candidates', reason)

    def test_duplicate_rows_same_target_still_auto(self):
        _games, (index, _reason) = self.select(
            [MC_TITLE_ONLY, dict(MC_TITLE_ONLY)])
        self.assertIsNotNone(index)


class AppSignIn1054(unittest.TestCase):
    def run_sign_in(self, titles):
        import os
        from unittest import mock
        from engine import app
        broker = FakeBroker(titles)
        broker.close = lambda: None
        chosen = []
        with mock.patch.object(os, 'name', 'nt'), \
                mock.patch.object(app, 'broker_for',
                                  return_value=broker), \
                mock.patch.object(app, 'choose_game',
                                  side_effect=lambda i: chosen.append(i)
                                  or [{'container': 'W'}]):
            result = app.sign_in()
        return result, chosen

    def test_sign_in_skips_picker_straight_to_worlds(self):
        result, chosen = self.run_sign_in([OTHER, MC_TITLE_ONLY])
        self.assertTrue(result['autoSelected'])
        self.assertEqual(result['games'], [])
        self.assertEqual(result['worlds'], [{'container': 'W'}])
        self.assertEqual(len(chosen), 1)

    def test_sign_in_no_match_fallback_list(self):
        result, chosen = self.run_sign_in([OTHER])
        self.assertFalse(result['autoSelected'])
        self.assertEqual([g['name'] for g in result['games']],
                         ['Other Game'])
        self.assertEqual(chosen, [])
        self.assertIn('1828326430', result['reason'])
