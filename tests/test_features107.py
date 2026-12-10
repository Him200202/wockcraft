import io, json, sys, time, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import minecraft, moblab, proof, worldtools
from engine.minecraft import Tag, INT, LONG, BYTE, STRING, COMPOUND, FLOAT, LIST, SHORT

def synthetic(extra=None, player=True):
    root = {'LevelName': Tag(STRING, 'Test World'), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'Time': Tag(LONG, 50000),
            'RandomSeed': Tag(LONG, 424242), 'commandsEnabled': Tag(BYTE, 0)}
    if player:
        root['Player'] = Tag(COMPOUND, {'PlayerLevel': Tag(INT, 3)})
    root.update(extra or {})
    return minecraft.build_level_dat(10, root)

def world(extra=None, player=True):
    return {'level.dat': synthetic(extra, player), 'db/000001.log': b'x'}

def pack_zip(module_type, name='Pack', extra_files=None):
    manifest = {'format_version': 2,
                'header': {'name': name, 'uuid': 'aaaaaaaa-0000-4000-8000-000000000001',
                           'version': [1, 2, 3]},
                'modules': [{'type': module_type,
                             'uuid': 'aaaaaaaa-0000-4000-8000-000000000002',
                             'version': [1, 0, 0]}]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('manifest.json', json.dumps(manifest))
        for k, v in (extra_files or {}).items():
            z.writestr(k, v)
    return buf.getvalue()

class SkinPackTests(unittest.TestCase):
    def test_skin_pack_attach(self):
        data = pack_zip('skin_pack', 'Cool Skins', {'skins.json': '{"skins":[]}'})
        packs = moblab.read_pack(data)
        self.assertEqual(packs[0]['kind'], 'skin')
        files, changes = moblab.apply_mob_preset(world(), 'skin_pack', pack_data=data)
        entries = json.loads(files['world_resource_packs.json'])
        self.assertEqual(entries[0]['pack_id'], packs[0]['uuid'])
        self.assertTrue(any(k.startswith('resource_packs/') and k.endswith('skins.json')
                            for k in files))
        self.assertTrue(any('skin pack' in c for c in changes))
    def test_skin_pack_refusals(self):
        with self.assertRaises(minecraft.MinecraftError):  # no skins.json
            moblab.read_pack(pack_zip('skin_pack'))
        with self.assertRaises(minecraft.MinecraftError):  # not a skin pack
            moblab.apply_mob_preset(world(), 'skin_pack',
                                    pack_data=pack_zip('resources'))

class PackRemovalTests(unittest.TestCase):
    def test_list_and_remove(self):
        files, _ = moblab.attach_packs(world(), moblab.read_pack(
            pack_zip('resources', 'Tex')))
        listed = moblab.list_attached_packs(files)
        self.assertEqual([(p['kind'], p['name']) for p in listed],
                         [('resource', 'Tex')])
        new, changes = moblab.remove_pack(files, 'resource', listed[0]['pack_id'])
        self.assertEqual(json.loads(new['world_resource_packs.json']), [])
        self.assertFalse(any(k.startswith('resource_packs/') for k in new))
        self.assertTrue(any('missing' in c for c in changes))
        with self.assertRaises(minecraft.MinecraftError):
            moblab.remove_pack(new, 'resource', listed[0]['pack_id'])

class PresetPackageTests(unittest.TestCase):
    def test_packages_preview(self):
        for name in minecraft.PRESET_PACKAGES:
            opts = {'preset_package': name, 'experimental_ack': True}
            new, changes = minecraft.apply_quick_options(synthetic(), opts)
            self.assertTrue(any('Preset package' in c for c in changes), name)
            minecraft.parse_level_dat(new)
        new, _ = minecraft.apply_quick_options(
            synthetic(), {'preset_package': 'horror_night'})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['Difficulty'].value, 3)
        self.assertEqual(root['dodaylightcycle'].value, 0)
    def test_maxed_needs_ack_and_unknown_refused(self):
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(),
                                          {'preset_package': 'maxed_survival'})
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(),
                                          {'preset_package': 'nope'})

class ProofCardTests(unittest.TestCase):
    def test_svg(self):
        svg = proof.proof_card_svg('My <World>', ['Gamemode: creative'],
                                   thumbnail=b'\xff\xd8\xffx',
                                   thumbnail_type='image/jpeg', version='1.0.10')
        self.assertIn('WOCKCRAFT', svg)
        self.assertIn('My &lt;World&gt;', svg)
        self.assertIn('data:image/jpeg;base64,', svg)
        self.assertIn('#000000', svg)
        self.assertIn('Gamemode: creative', svg)

class SeedTests(unittest.TestCase):
    def test_seed_info(self):
        info = worldtools.seed_info(world())
        self.assertEqual(info['seed'], 424242)
        self.assertIn('chunkbase.com/apps/seed-map', info['viewer'])

class GearTests(unittest.TestCase):
    def test_enchant_armor(self):
        new, changes = minecraft.apply_quick_options(synthetic(), {
            'armor_material': 'diamond',
            'gear_enchants': {'protection': 4, 'sharpness': 5,
                              'efficiency': 5, 'unbreaking': 3, 'mending': 1}})
        _v, root = minecraft.parse_level_dat(new)
        items = root['Player'].value['Inventory'].value[1]
        names = [i.value['Name'].value for i in items]
        self.assertIn('minecraft:diamond_chestplate', names)
        self.assertIn('minecraft:diamond_sword', names)
        sword = items[names.index('minecraft:diamond_sword')]
        ench = {e.value['id'].value: e.value['lvl'].value
                for e in sword.value['tag'].value['ench'].value[1]}
        self.assertEqual(ench[minecraft.ENCHANT['sharpness']], 5)
    def test_overcap_gate_and_no_player_skip(self):
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(), {
                'armor_material': 'iron', 'gear_enchants': {'protection': 9}})
        new, changes = minecraft.apply_quick_options(synthetic(), {
            'armor_material': 'iron', 'gear_enchants': {'protection': 9},
            'experimental_ack': True})
        self.assertTrue(any('over-cap' in c for c in changes))
        _new, changes = minecraft.apply_quick_options(
            synthetic(player=False), {'armor_material': 'iron'})
        self.assertTrue(any('skipped' in c for c in changes))

class ScoreboardTests(unittest.TestCase):
    def test_viewer_present_and_absent(self):
        obj = Tag(COMPOUND, {'Objectives': Tag(LIST, (COMPOUND, [
            Tag(COMPOUND, {'Name': Tag(STRING, 'kills'),
                           'Criteria': Tag(STRING, 'dummy')})]))})
        got = minecraft.scoreboard_summary(world({'scoreboard': obj}))
        self.assertTrue(got['present'])
        self.assertEqual(got['objectives'][0]['Name'], 'kills')
        self.assertFalse(minecraft.scoreboard_summary(world())['present'])

class TemplateUnlockTests(unittest.TestCase):
    def test_unlock(self):
        data = synthetic({'isWorldTemplate': Tag(BYTE, 1),
                          'lockedTemplate': Tag(BYTE, 1)})
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(data, {'template_unlock': True})
        new, changes = minecraft.apply_quick_options(
            data, {'template_unlock': True, 'experimental_ack': True})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['isWorldTemplate'].value, 0)
        self.assertEqual(root['lockedTemplate'].value, 0)
        _n, changes = minecraft.apply_quick_options(
            synthetic(), {'template_unlock': True, 'experimental_ack': True})
        self.assertTrue(any('skipped' in c for c in changes))

class StructureTests(unittest.TestCase):
    def structure_bytes(self):
        root = {'format_version': Tag(INT, 1),
                'size': Tag(LIST, (INT, [Tag(INT, 1), Tag(INT, 1), Tag(INT, 1)])),
                'structure': Tag(COMPOUND, {})}
        payload = bytearray(b'\x0a\x00\x00')
        return bytes(minecraft._write_payload(payload, COMPOUND, root))
    def test_import(self):
        files, changes = worldtools.import_structure(
            world(), self.structure_bytes(), 'my house.mcstructure')
        self.assertIn('structures/my_house.mcstructure', files)
        self.assertTrue(any('structure block' in c for c in changes))
        with self.assertRaises(minecraft.MinecraftError):
            worldtools.import_structure(world(), b'not nbt', 'x.mcstructure')

class ScheduleTests(unittest.TestCase):
    def test_timer_snapshots_while_open(self):
        import tempfile
        from engine import app
        old_data, old_files, old_container = app.DATA, app.SESSION.get('files'), app.SESSION.get('container')
        with tempfile.TemporaryDirectory() as td:
            app.DATA = Path(td)
            app.SESSION.update(files=world(), container='w1,savedgame')
            try:
                with self.assertRaises(Exception):
                    app.set_backup_schedule(7)
                app.set_backup_schedule(15, _seconds=0.05)
                time.sleep(0.35)
                app.set_backup_schedule(0)
                self.assertTrue(app.SCHEDULE['last'])
                self.assertTrue(Path(app.SCHEDULE['last']).is_dir())
            finally:
                app.set_backup_schedule(0)
                app.DATA = old_data
                app.SESSION.update(files=old_files, container=old_container)

class Ui107Tests(unittest.TestCase):
    def test_ui_hooks_and_version(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'ui/index.html').read_text()
        for hook in ('preset_package', 'skinPackFile', 'listPacks', 'proofCard',
                     'copySeed', 'seedMapLink', 'armor_material', 'data-enchant',
                     'scoreboardBtn', 'template_unlock', 'structureFile',
                     'backupSchedule', 'v1.0.10'):
            self.assertIn(hook, html)
        from engine import app
        self.assertEqual(app.VERSION, '1.0.10')

if __name__ == '__main__':
    unittest.main()
