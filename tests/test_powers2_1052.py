"""1.0.52 Powers round 2 + UI simplify."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import powers1049 as pw
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
NEW = ('auto_smelt', 'xp_magnet', 'wall_climb', 'night_vision',
       'grave', 'backpack')


class Powers2(unittest.TestCase):
    def test_all_twelve_powers(self):
        self.assertEqual(len(pw.POWER_IDS), 12)
        for pid in NEW:
            self.assertIn(pid, pw.POWER_IDS)
            self.assertIn('data-power="%s"' % pid, HTML)

    def test_script_sections(self):
        s = pw.build_script(list(NEW))
        for token in ('playerBreakBlock', 'silk_touch', 'minecraft:xp_orb',
                      'getBlockFromViewDirection', 'night_vision',
                      'entityDie', 'ender_inventory', 'ItemStack'):
            self.assertIn(token, s)
        self.assertTrue(s.startswith('// wockcraft-powers:auto_smelt'))

    def test_only_picked_powers_in_script(self):
        s = pw.build_script(['night_vision'])
        self.assertNotIn('entityDie', s)
        self.assertNotIn('ender_inventory', s)

    def test_backpack_honest_copy(self):
        self.assertIn('swap inventory with your 27-slot ender storage', HTML)
        self.assertIn('no script API to open a chest screen',
                      pw.build_script(['backpack']))

    def test_no_stale_backup_copy(self):
        self.assertNotIn('Backup is kept', pw.apply_powers.__doc__ or '')
        src = (ROOT / 'engine/powers1049.py').read_text(encoding='utf-8')
        self.assertNotIn('Backup is kept', src)

    def test_ui_simplify(self):
        self.assertIn('1.0.52 simplify', HTML)
        self.assertIn('<summary>Diagnostics</summary>', HTML)
        for tab in ('world', 'player', 'inventory', 'import'):
            self.assertIn('data-tab="%s"' % tab, HTML)


if __name__ == '__main__':
    unittest.main()
