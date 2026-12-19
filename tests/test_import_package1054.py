"""1.0.55 Import Package: zip -> scan (writes nothing) -> confirm ->
persistent library with real extracted thumbnails; apply reuses the
Import queue / Script Injects. Synthetic fixtures only."""
import base64, io, json, os, struct, subprocess, sys, tempfile
import unittest, zipfile, zlib
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, import_package1054 as pkg, minecraft
from engine.minecraft import Tag, BYTE, COMPOUND, INT, LIST, LONG, STRING
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
BP = '11111111-2222-4333-8444-555555555555'
RP = '22222222-3333-4444-8555-666666666666'


def png(rgb=(64, 128, 192), w=32, h=32):
    def chunk(k, d):
        return (struct.pack('>I', len(d)) + k + d
                + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff))
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def zipped(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w', zipfile.ZIP_DEFLATED) as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return b.getvalue()


def world_files(name='Castle', icon=True):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1)}
    f = {'level.dat': minecraft.build_level_dat(10, root),
         'db/CURRENT': b'x\n', 'levelname.txt': name.encode()}
    if icon:
        f['world_icon.png'] = png((200, 40, 40))
    return f


def pack(kind='data', name='Guns', uid=BP, files=None, icon=True):
    man = {'format_version': 2,
           'header': {'name': name, 'description': name + ' desc',
                      'uuid': uid, 'version': [2, 1, 0],
                      'min_engine_version': [1, 21, 0]},
           'modules': [{'type': kind,
                        'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                        'version': [2, 1, 0]}]}
    entries = {'manifest.json': json.dumps(man)}
    if icon:
        entries['pack_icon.png'] = png((40, 200, 40))
    entries.update(files or {})
    return zipped(entries)


def ogg():
    packet = (b'\x01vorbis' + struct.pack('<I', 0) + b'\x02'
              + struct.pack('<I', 44100) + b'\x00' * 12 + b'\xb8\x01')
    return (b'OggS\x00\x02' + b'\x00' * 8 + struct.pack('<III', 1, 0, 0)
            + bytes([1, len(packet)]) + packet)


def structure():
    root = {'format_version': Tag(INT, 1),
            'size': Tag(LIST, (INT, [Tag(INT, 1)] * 3)),
            'structure': Tag(COMPOUND, {})}
    return bytes(minecraft._write_payload(bytearray(b'\x0a\x00\x00'),
                                          COMPOUND, root))


def big_package():
    addon = zipped({'Guns BP.mcpack': pack(),
                    'Guns RP.mcpack': pack('resources', 'Guns RP', RP)})
    return zipped({
        'worlds/Castle.mcworld': zipped(world_files()),
        'packs/Skies/preview.png': png((40, 40, 220)),
        'packs/Skies/manifest.json': json.dumps({
            'format_version': 2,
            'header': {'name': 'Skies', 'uuid': RP, 'version': [1, 0, 0]},
            'modules': [{'type': 'resources',
                         'uuid': 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff',
                         'version': [1, 0, 0]}]}),
        'addons/Guns.mcaddon': addon,
        'structures/house.mcstructure': structure(),
        'scripts/hello.js': 'import { world } from "@minecraft/server";',
        'art/poster.png': png((220, 180, 40)),
        'music/song.ogg': ogg(),
        'readme.txt': 'notes',
        'junk.bin': b'not anything',
    })


class Scan(unittest.TestCase):
    def test_classifies_recursively_with_real_images(self):
        items, report = pkg.scan_package('mine.zip', big_package())
        kinds = sorted(i['kind'] for i in items)
        self.assertEqual(kinds, ['addon', 'disc', 'painting', 'resource',
                                 'script', 'structure', 'world'])
        by = {i['kind']: i for i in items}
        self.assertEqual(by['world']['name'], 'Castle')
        self.assertEqual(by['world']['thumb_source'], 'world_icon.png')
        self.assertEqual(by['resource']['name'], 'Skies')
        # Loose preview matched by folder, beats no pack_icon.
        self.assertEqual(by['resource']['thumb_source'], 'preview.png')
        self.assertEqual(by['addon']['thumb_source'], 'pack_icon.png')
        self.assertEqual(len(by['addon']['packs']), 2)
        self.assertIsNone(by['structure']['thumb'])
        self.assertEqual(report['withImages'], 4)
        self.assertEqual(len(report['unreadable']), 1)
        self.assertIn('junk.bin', report['unreadable'][0]['name'])

    def test_single_item_archives(self):
        items, _ = pkg.scan_package('a.mcworld', zipped(world_files()))
        self.assertEqual([i['kind'] for i in items], ['world'])
        items, _ = pkg.scan_package('a.mcpack', pack())
        self.assertEqual(items[0]['kind'], 'behavior')
        self.assertEqual(items[0]['version'], '2.1.0')
        self.assertEqual(items[0]['description'], 'Guns desc')
        addon = zipped({'bp.mcpack': pack(),
                        'rp.mcpack': pack('resources', 'RP', RP)})
        items, _ = pkg.scan_package('a.mcaddon', addon)
        self.assertEqual([i['kind'] for i in items], ['addon'])

    def test_world_folder_and_same_stem_preview(self):
        entries = {'MyWorld/' + k: v
                   for k, v in world_files('Folder', icon=False).items()}
        entries['MyWorld.png'] = png()
        entries['solo.mcpack'] = pack(icon=False)
        entries['solo.png'] = png((1, 2, 3))
        items, _ = pkg.scan_package('p.zip', zipped(entries))
        by = {i['kind']: i for i in items}
        self.assertEqual(by['world']['thumb_source'], 'MyWorld.png')
        self.assertEqual(by['behavior']['thumb_source'], 'solo.png')

    def test_skin_java_traversal_and_fake_image_refused(self):
        skin = pack('skin_pack', 'Skins', BP)
        data = zipped({'skins.mcpack': skin, 'mod.jar': b'PK\x03\x04x',
                       '../evil.mcpack': pack(),
                       'fake.png': b'not a png',
                       'ok.js': 'const x = 1;'})
        items, report = pkg.scan_package('p.zip', data)
        self.assertEqual([i['kind'] for i in items], ['script'])
        reasons = ' '.join(r['reason'] for r in report['refused'])
        self.assertIn('Skin packs', reasons)
        self.assertIn('Java mods', reasons)
        unread = ' '.join(r['name'] + r['reason']
                          for r in report['unreadable'])
        self.assertIn('evil', unread)
        self.assertIn('fake.png', unread)

    def test_dedupe_hash_and_uuid_version(self):
        data = big_package()
        items, _ = pkg.scan_package('mine.zip', data)
        with tempfile.TemporaryDirectory() as td:
            pkg.confirm_library(td, items)
            existing = pkg.load_library(td)
            again, report = pkg.scan_package('mine.zip', data, existing)
            self.assertEqual(again, [])
            self.assertEqual(len(report['duplicates']), len(items))
            # Same pack uuid+version, different bytes: still duplicate.
            changed = zipped({'other.mcpack': pack(
                files={'entities/x.json': '{}'})})
            again, report = pkg.scan_package('c.zip', changed, existing)
            self.assertEqual(again, [])
            self.assertEqual(len(report['duplicates']), 1)

    def test_zip_bomb_guard(self):
        bomb = zipped({'big.bin': b'\x00' * (600 * 1024 * 1024)})
        with self.assertRaises(Exception) as cm:
            pkg.scan_package('bomb.zip', bomb)
        self.assertIn('zip-bomb', str(cm.exception))


class Library(unittest.TestCase):
    def test_persist_two_process_and_delete(self):
        items, _ = pkg.scan_package('mine.zip', big_package())
        with tempfile.TemporaryDirectory() as td:
            saved = pkg.confirm_library(td, items)
            self.assertEqual(len(saved), len(items))
            world = next(i for i in saved if i['kind'] == 'world')
            self.assertTrue(world['hasImage'])
            thumb = pkg.item_thumb(td, world['id'])
            self.assertEqual(thumb[1], 'image/png')
            # Fresh process reads the same library off disk.
            code = ('import sys; sys.path.insert(0, %r);'
                    'from engine import import_package1054 as p;'
                    'print(len(p.library_public(%r)))' % (str(ROOT), td))
            out = subprocess.run([sys.executable, '-c', code],
                                 capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), str(len(items)), out.stderr)
            left = pkg.delete_item(td, world['id'])
            self.assertEqual(len(left), len(items) - 1)
            self.assertFalse((Path(td) / 'items' / world['id']).exists())


class AppFlow(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.session, self.state = dict(app.SESSION), dict(app.STATE)
        app.SESSION.update(import_queue={}, package_scan=None)
        patcher = mock.patch.object(app, 'DATA', Path(self.td.name))
        patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(self.td.cleanup)

    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self.session)
        app.STATE.clear(); app.STATE.update(self.state)

    def b64(self, x):
        return base64.b64encode(x).decode()

    def test_scan_writes_nothing_cancel_discards_confirm_saves(self):
        report = app.scan_package(
            {'name': 'mine.zip', 'data': self.b64(big_package())})
        self.assertEqual(report['total'], 7)
        self.assertEqual(app.package_library()['items'], [])
        app.cancel_package({})
        with self.assertRaises(Exception):
            app.confirm_package({'token': report['token']})
        report = app.scan_package(
            {'name': 'mine.zip', 'data': self.b64(big_package())})
        out = app.confirm_package({'token': report['token']})
        self.assertEqual(out['added'], 7)
        self.assertEqual(len(app.package_library()['items']), 7)

    def test_apply_reuses_queue_and_injects(self):
        report = app.scan_package(
            {'name': 'mine.zip', 'data': self.b64(big_package())})
        app.confirm_package({'token': report['token']})
        items = app.package_library()['items']
        addon = next(i for i in items if i['kind'] == 'addon')
        out = app.apply_package_item({'id': addon['id']})
        self.assertEqual(out['applied'], 'queue')
        self.assertEqual(out['item']['kind'], 'pack')
        self.assertIn(out['item']['id'], app.SESSION['import_queue'])
        script = next(i for i in items if i['kind'] == 'script')
        out = app.apply_package_item({'id': script['id']})
        self.assertEqual(out['applied'], 'script')
        self.assertEqual([i['name'] for i in app.inject_library()['injects']],
                         ['hello'])

    def test_ui_section(self):
        for token in ('Import Package', 'id="pkgBtn"', 'id="pkgGrid"',
                      'id="pkgSearch"', 'id="pkgFilter"',
                      'No image in package', 'Confirm import',
                      '/api/package/scan', '/api/package/confirm',
                      '/api/package/library', 'Worlds', 'Addons',
                      'Structures', 'Scripts'):
            self.assertIn(token, HTML, token)
        self.assertNotIn('Skip to content', HTML)
        self.assertNotIn('class="skip"', HTML)
        panel = HTML.split('id="panel-import"', 1)[1]
        self.assertLess(panel.index('id="importBtn"'),
                        panel.index('Import Package'))


if __name__ == '__main__':
    unittest.main()
