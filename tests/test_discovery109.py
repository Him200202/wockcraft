import base64
import json
import unittest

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
