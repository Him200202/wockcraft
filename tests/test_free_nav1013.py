import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import app

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')

class NavigateTests(unittest.TestCase):
    def setUp(self):
        self._state = dict(app.STATE)
        self._session = dict(app.SESSION)

    def tearDown(self):
        app.STATE.clear(); app.STATE.update(self._state)
        app.SESSION.clear(); app.SESSION.update(self._session)

    def test_every_step_navigates(self):
        for step in app.STEPS:
            self.assertEqual(app.navigate(step), {})
            self.assertEqual(app.STATE['stage'], step)
            self.assertEqual(app.public_state()['step'], step)

    def test_unknown_step_refused_and_stage_kept(self):
        app.STATE['stage'] = 'edit'
        with self.assertRaises(Exception):
            app.navigate('nowhere')
        self.assertEqual(app.STATE['stage'], 'edit')

    def test_navigate_preserves_everything_else(self):
        # The whole point: moving tabs never clears state.
        app.STATE.update(identity={'gamertag': 'Tester', 'xuid': '1'},
                         games=[{'name': 'Minecraft'}],
                         worlds=[{'container': 'w,savedgame'}],
                         selected={'container': 'w,savedgame',
                                   'levelName': 'Test World'},
                         backup='/tmp/backup', changes=['a change'],
                         pendingSend='World edit')
        before = dict(app.STATE)
        for step in ('connect', 'signin', 'download', 'operations', 'edit', 'send'):
            app.navigate(step)
            for key in ('identity', 'games', 'worlds', 'selected',
                        'backup', 'changes', 'pendingSend'):
                self.assertEqual(app.STATE[key], before[key], (step, key))
        self.assertEqual(app.public_state()['step'], 'send')

    def test_ui_step_mapping(self):
        self.assertEqual(app.ui_step('choose-game'), 'signin')
        self.assertEqual(app.ui_step('done'), 'send')
        self.assertEqual(app.ui_step('edit'), 'edit')
        self.assertEqual(app.ui_step('bogus'), 'connect')
        self.assertEqual(app.ui_step(None), 'connect')

class UiFreeNavTests(unittest.TestCase):
    def test_all_six_step_buttons_present_and_wired(self):
        for step in ('connect', 'signin', 'download', 'operations', 'edit', 'send'):
            self.assertIn('data-step="%s"' % step, HTML)
        # Clicking a step navigates; no step button is ever disabled.
        self.assertIn("goStep(b.dataset.step)", HTML)
        self.assertNotIn("step.disabled", HTML)
        self.assertIn("el.disabled=false", HTML)

    def test_navigation_helpers_present(self):
        for hook in ('function goStep', 'function showStepCards',
                     'function hasUnsavedEdits', 'function markEditsSaved',
                     '/api/navigate', 'function keyFor'):
            self.assertIn(hook, HTML)

    def test_only_unsaved_edits_prompt(self):
        # 1.0.31: no Preview button, no leaving-Edit prompt; Send
        # auto-recompiles unsaved edits.
        self.assertNotIn("have not previewed yet", HTML)
        self.assertIn("hasUnsavedEdits()", HTML)
        self.assertEqual(HTML.count("window.confirm('You have edits"), 0)

    def test_state_adoption_not_identity_forcing(self):
        # showState adopts the server-reported tab; it must not force
        # Edit from selected or Download from identity alone.
        self.assertIn("s.step", HTML)
        self.assertIn("showStepCards(s.step)", HTML)
        self.assertNotIn("if(s&&s.selected){setStep('edit')}", HTML)
        self.assertNotIn("else if(s&&s.identity){setStep('download')}", HTML)

    def test_flow_buttons_use_free_navigation(self):
        self.assertIn("goStep('signin')", HTML)
        self.assertIn("goStep('edit')", HTML)
        self.assertIn("goStep('send')", HTML)
        self.assertIn("goStep('download')", HTML)

    def test_preview_rebaselines_so_it_stops_prompting(self):
        self.assertIn("markEditsSaved()", HTML)
        self.assertIn("savedOneShot", HTML)

    def test_version_1013(self):
        self.assertEqual(app.VERSION, '1.0.43')
        self.assertIn('v1.0.43', HTML)

if __name__ == '__main__':
    unittest.main()
