"""1.0.53: Script Injects + Morph + Giant/Tiny + World Events."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import powers1049 as pw
from engine.minecraft import MinecraftError
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
GOOD = 'import { world } from "@minecraft/server";\nworld.sendMessage("hi");'


class Crazy(unittest.TestCase):
    def test_inject_syntax_checked_never_run(self):
        ok, how, err = pw.syntax_check(GOOD)
        self.assertTrue(ok, err)
        ok, how, err = pw.syntax_check('const x = {;')
        self.assertFalse(ok)
        with self.assertRaises(MinecraftError):
            pw.build_script([], injects=[{'name': 'bad', 'code': 'const x={;'}])
        with self.assertRaises(MinecraftError):
            pw.check_inject('big', 'x' * (pw.MAX_INJECT_BYTES + 1))

    def test_pack_contains_inject_module_isolated(self):
        pack = pw.build_powers_pack(
            [], injects=[{'name': 'mine', 'code': GOOD}])
        self.assertEqual(pack['files']['scripts/inject_0.js'].decode(), GOOD)
        main = pack['files']['scripts/main.js'].decode()
        self.assertIn('import("./inject_0.js")', main)
        self.assertIn('.catch(', main)
        self.assertIn('// wockcraft-injects:mine', main)

    def test_morph_scale_events_markers_and_js(self):
        s = pw.build_script([], morph='spider', scale=0.5,
                            events=['blood_moon', 'treasure_hunt'], freq=7)
        for token in ('// wockcraft-morph:spider', '// wockcraft-scale:0.5',
                      'blood_moon,treasure_hunt:7', 'fog_crimson_forest',
                      'spawnEntity', 'minecraft:scale'):
            self.assertIn(token, s)
        with self.assertRaises(MinecraftError):
            pw.build_script([], morph='dragon')
        with self.assertRaises(MinecraftError):
            pw.build_script([], scale=3)

    def test_current_reads_crazy_markers(self):
        pack = pw.build_powers_pack(['double_jump'], morph='bat', scale=2,
                                    events=['mob_invasion'], freq=1)
        # Simulate visible pack folder like moblab._visible_packs reads.
        files = {'world_behavior_packs.json': (
            '[{"pack_id": "%s", "version": [1,0,0]}]' % pw.HEADER_UUID
        ).encode()}
        for name, data in pack['files'].items():
            files['behavior_packs/Wockcraft Powers/' + name] = data
        state = pw.current_powers(files)
        self.assertTrue(state['attached'], state)
        self.assertEqual(state['morph'], 'bat')
        self.assertEqual(state['scale'], 2)
        self.assertEqual(state['events'], ['mob_invasion'])

    def test_ui_sections_honest(self):
        for token in ('Morph pack', 'Giant / Tiny player', 'World Events',
                      'Script Injects', 'only inject scripts you trust',
                      'never run on this PC', 'data-event="blood_moon"',
                      'id="morphPick"', 'id="scalePick"', 'id="injectCode"'):
            self.assertIn(token, HTML)
        for banned in ('NPC town', 'structure printer', 'custom dimension'):
            self.assertNotIn(banned, HTML)


if __name__ == '__main__':
    unittest.main()
