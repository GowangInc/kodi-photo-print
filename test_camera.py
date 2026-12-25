"""Kodi and CUPS are doubles. The renderer and filesystem access are real."""
import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from PIL import Image

ROOT = Path(__file__).resolve().parent / 'script.camera.print'
sys.path.insert(0, str(ROOT))
import media
import worker


class Window:
    def __init__(self, xml, root, skin, res):
        tree = ET.parse(Path(root, 'resources/skins', skin, res, xml))
        self.buttons = [int(b.get('id')) for b in tree.findall('.//control[@type="grouplist"]/control')]
        self.controls = {int(c.get('id')): Mock(visible=True) for c in tree.findall('.//control[@id]')
                         if c.get('type') != 'grouplist'}
        for control in self.controls.values():
            control.setVisible.side_effect = lambda value, c=control: setattr(c, 'visible', value)
        preview = tree.find('.//control[@id="11"]')
        self.controls[11].getPosition.return_value = (int(preview.findtext('left')), int(preview.findtext('top')))
        self.controls[11].getWidth.return_value = int(preview.findtext('width'))
        self.controls[11].getHeight.return_value = int(preview.findtext('height'))
        self.closed = False

    def getControl(self, key):
        return self.controls[key]

    def setFocusId(self, key):
        assert self.controls[key].visible
        self.focus = key
        self.onFocus(key)

    def close(self):
        self.closed = True

    def doModal(self):
        self.onInit()
        gui.drive(self)
        assert self.closed

    def keys(self, *keys):
        for key in keys:
            assert not self.closed
            if key == 'OK':
                self.onClick(self.focus)
            else:
                if key in ('U', 'D') and not self.moving:
                    visible = [k for k in self.buttons if self.controls[k].visible]
                    self.focus = visible[visible.index(self.focus) + (1 if key == 'D' else -1)]
                self.onAction(Mock(getId=lambda: {'L': 1, 'R': 2, 'U': 3, 'D': 4, 'Back': 92}[key]))


dialog = Mock()
home = Mock()
addon = Mock()
addon.getAddonInfo.side_effect = {'path': str(ROOT), 'profile': '.'}.__getitem__
gui = SimpleNamespace(WindowXMLDialog=Window, Dialog=lambda: dialog, Window=lambda _: home)
xbmc = Mock()
sys.modules.update(xbmc=xbmc, xbmcgui=gui, xbmcaddon=SimpleNamespace(Addon=lambda _: addon),
                   xbmcvfs=SimpleNamespace(translatePath=str))
import picker


def mount_id(path):
    fd = os.open(path, os.O_PATH)
    try:
        return next(line.split()[1] for line in Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines()
                    if line.startswith('mnt_id:'))
    finally:
        os.close(fd)


class Camera(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT.parent)
        self.addCleanup(temp.cleanup)
        picker.PROFILE = Path(temp.name)
        self.card = picker.PROFILE / 'card'
        self.card.mkdir()
        self.mid = mount_id(self.card)
        self.sources = {self.mid: str(self.card)}
        self.file = self.card / 'One.JPG'
        worker.sample(0).save(self.file)
        self.before = self.file.read_bytes()
        self.addCleanup(lambda: self.assertEqual(self.file.read_bytes(), self.before))
        dialog.reset_mock(return_value=True, side_effect=True)
        home.getProperty.return_value = ''
        xbmc.Player.return_value.isPlaying.side_effect = None
        xbmc.Player.return_value.isPlaying.return_value = False
        self.conditions = set()
        xbmc.getCondVisibility.side_effect = lambda expression: bool(
            self.conditions.intersection(expression.split(' | ')))
        self.settings = {'queue': '', 'ipps': '', 'uuid': ''}
        addon.getSettingString.side_effect = self.settings.__getitem__
        addon.getSettingBool.return_value = False
        addon.setSettingString.side_effect = self.settings.__setitem__
        self.cups = Mock()
        self.cups.getPrinters.return_value = {'WiFi': {'device-uri': 'ipp://printer/'},
                                             'Test': {'device-uri': 'usb://Example'}}
        self.cups.getPrinterAttributes.return_value = {'printer-is-accepting-jobs': True,
                                                       'media-supported': ['na_index-4x6_4x6in', 'om_card_100x148mm']}
        self.jobs = []
        self.cups.printFile.side_effect = self.submit
        self.actions = []
        self.run_worker = real = picker.worker

        def isolated(action, *args, **kwargs):
            self.actions.append(action)
            if action == 'render':
                return real(action, *args, **kwargs)
            with patch.dict(sys.modules, cups=SimpleNamespace(Connection=lambda host: self.cups)):
                return worker.main(action, *args)

        guard = patch.object(picker, 'worker', isolated)
        guard.start()
        self.addCleanup(guard.stop)

    def submit(self, name, path, title, options):
        self.jobs.append((name, Path(path).read_bytes(), options))
        return 42

    def launch(self, choices, drive):
        dialog.select.side_effect = choices
        gui.drive = drive
        with patch.object(media, 'mounts', return_value=self.sources):
            runpy.run_path(str(ROOT / 'default.py'), run_name='__main__')

    def test_demo_remote(self):
        saved = picker.PROFILE / 'demo-print.jpg'
        dialog.yesno.side_effect = [False, True]

        def drive(w):
            self.assertIn('DEMO', w.controls[10].setLabel.call_args.args[0])
            w.keys('R')
            with Image.open(w.page) as photo:
                self.assertEqual(photo.size, (1200, 1776))
            w.keys('L', 'OK')
            self.assertFalse(saved.exists())
            original = w.page.read_bytes()
            with Image.open(w.page) as photo:
                self.assertLess(min(photo.getpixel((0, 0))), 220)
            w.keys('D', 'D', 'OK')
            with Image.open(w.page) as photo:
                self.assertEqual(photo.size, (1200, 1776))
            w.keys('D', 'OK')
            self.assertEqual(w.page.read_bytes(), original)
            w.keys('D', 'OK')
            with Image.open(w.page) as photo:
                self.assertGreater(min(photo.getpixel((0, 0))), 245)
            w.keys('OK', 'D', 'OK', 'L')
            self.assertNotEqual(w.page.read_bytes(), original)
            w.keys('Back')
            self.assertEqual(w.page.read_bytes(), original)
            w.keys('U', 'OK', 'D', 'OK')
            self.assertEqual(w.page.read_bytes(), original)
            w.keys('U', 'OK', 'R', 'OK', 'U', 'U', 'U', 'U', 'U', 'OK')
            self.assertNotEqual(saved.read_bytes(), original)
            self.assertEqual(saved.read_bytes(), Path(w.controls[11].setImage.call_args.args[0]).read_bytes())
            w.keys('Back')

        self.launch([1], drive)
        self.assertEqual(set(self.actions), {'render'})
        self.assertEqual(dialog.yesno.call_count, 2)

    def test_camera_confirm_cancel_and_remember(self):
        dialog.yesno.side_effect = [False, True]

        def drive(w):
            w.keys('D', 'D', 'D', 'OK', 'U', 'U', 'U', 'OK')
            self.assertFalse(self.jobs)
            w.keys('OK', 'OK')
            self.assertFalse(self.jobs)
            w.keys('D', 'U', 'OK', 'OK', 'OK', 'Back')
            name, page, options = self.jobs[0]
            self.assertEqual(name, 'Test')
            self.assertEqual(options['copies'], '1')
            self.assertEqual(options['media'], 'om_card_100x148mm')
            self.assertEqual(options['orientation-requested'], '3')
            self.assertEqual(page, w.page.read_bytes())

        self.launch([0, 0], drive)
        self.assertEqual(self.actions.count('list'), 1)
        self.assertEqual(self.settings['queue'], 'Test')
        self.assertEqual(len(self.jobs), 1)
        self.assertFalse(list(picker.PROFILE.rglob('page-*.jpg')))

    def test_repeat_and_replace_on_each_sheet(self):
        Image.new('RGB', (120, 180), 'red').save(self.card / 'Red.jpg')
        self.settings['queue'] = 'Test'
        dialog.yesno.return_value = True

        def drive(w):
            w.keys('D', 'OK')
            with Image.open(w.page) as page:
                self.assertEqual(page.size, (1200, 1776))
                for y in range(rows):
                    for x in range(cols):
                        self.assertLess(page.getpixel(((2*x+1)*600//cols, (2*y+1)*888//rows))[0], 240)
                if choice == 2:
                    self.assertLess(max(page.getpixel((10, 90))), 60)
                    self.assertGreater(min(page.getpixel((30, 38))), 230)
                if cols == 2:
                    self.assertGreater(min(page.getpixel((600, 144))), 230)
                if rows > 1 and choice != 2:
                    self.assertGreater(min(page.getpixel((144, 1776//rows))), 230)
            frame = w.controls[13]
            self.assertTrue(frame.visible)
            start = frame.setPosition.call_args.args
            self.assertEqual(start, (402, 145))
            self.assertEqual(frame.setWidth.call_args.args, (round(800 * 1200 / 1776 / cols),))
            self.assertEqual(frame.setHeight.call_args.args, (round(800 / rows),))
            page_before = w.page
            w.keys('D', 'OK', *('R' * cols), *('D' * rows))
            self.assertEqual(frame.setPosition.call_args.args,
                             (round(672 + (0.5 - 1/cols) * 800 * 1200 / 1776),
                              round(145 + (rows - 1) * 800 / rows)))
            self.assertEqual(w.page, page_before)
            w.keys('OK', 'R')
            with Image.open(w.page) as page:
                for y in range(rows):
                    for x in range(cols):
                        pixel = page.getpixel(((2*x+1)*600//cols, (2*y+1)*888//rows))
                        self.assertEqual(pixel[0] > 245 and pixel[1] < 10, (x, y) == (cols-1, rows-1))
            w.keys('U', 'U', 'OK', 'OK', 'Back')
            self.assertEqual(self.jobs[-1][1], w.page.read_bytes())
            self.assertEqual(self.jobs[-1][2]['orientation-requested'], '3')
            self.assertEqual(self.jobs[-1][2]['copies'], '1')

        for choice, (cols, rows) in enumerate([(2, 1), (2, 3), (1, 2), (2, 2), (2, 4)], 1):
            with self.subTest(layout=choice):
                self.launch([0, choice], drive)
                self.assertEqual(len(self.jobs), choice)

    def test_slot_edits_and_layout_changes(self):
        def drive(w):
            self.assertFalse(w.controls[13].visible)
            w.keys('D', 'OK', 'D', 'OK', 'R', 'OK')
            left, right = (20, 20, 580, 1756), (620, 20, 1180, 1756)
            with Image.open(w.page) as page:
                first, second = page.crop(left).tobytes(), page.crop(right).tobytes()
            w.keys('D', 'OK')  # rotate only the right-hand bookmark
            with Image.open(w.page) as page:
                self.assertEqual(page.crop(left).tobytes(), first)
                self.assertNotEqual(page.crop(right).tobytes(), second)
            w.keys('U', 'U', 'OK', 'D', 'OK', 'D', 'OK', 'R')  # grid, change last slot
            before = w.page.read_bytes()
            w.keys('U', 'OK', 'D', 'OK', 'L', 'U', 'Back')  # cancel both selectors
            self.assertEqual(w.controls[13].setPosition.call_args.args, (672, 545))
            self.assertEqual(w.page.read_bytes(), before)
            w.keys('U', 'OK')  # full photo keeps selected portrait
            self.assertFalse(w.controls[13].visible)
            with Image.open(w.page) as page:
                self.assertEqual(page.size, (1200, 1776))
                self.assertGreater(page.getpixel((100, 100))[0], 240)
            w.keys('Back')
        self.launch([1, 1, 4, -1, 0], drive)
        self.assertFalse(self.jobs)

    def test_missing_slot_blocks_previous_sheet(self):
        (self.card / 'Two.jpg').write_bytes(b'broken')

        def drive(w):
            w.keys('D', 'OK', 'D', 'OK', 'R', 'D', 'D', 'OK', 'R', 'U', 'U', 'OK')
            self.assertIsNone(w.page)
            self.assertFalse(w.controls[13].visible)
            self.assertFalse(self.jobs)
            dialog.yesno.assert_not_called()
            w.keys('Back')
        self.launch([0, 2], drive)

    def test_highlight_does_not_change_saved_sheet(self):
        addon.getSettingBool.return_value = True
        dialog.yesno.return_value = True

        def drive(w):
            w.keys('D', 'OK', 'D', 'OK')
            original = w.page.read_bytes()
            self.assertFalse(any(w.controls[b].visible for b in w.buttons))
            self.assertTrue(w.controls[w.focus].visible)
            w.keys('R', 'D', 'D', 'OK')
            self.assertTrue(w.controls[w.focus].visible)
            self.assertEqual(w.controls[13].setPosition.call_args.args, (672, 678))
            w.keys('D', 'D', 'D', 'D', 'OK', 'L')  # adjust crop in the selected frame
            self.assertTrue(w.controls[104].visible)
            self.assertLessEqual(w.controls[107].setPosition.call_args.args[0] + 520, 0)
            self.assertNotEqual(w.page.read_bytes(), original)
            self.assertEqual(w.controls[13].setPosition.call_args.args, (672, 678))
            w.keys('Back', 'U', 'U', 'U', 'U', 'U', 'U', 'OK', 'Back')
            self.assertEqual((picker.PROFILE / 'demo-print.jpg').read_bytes(), original)

        self.launch([1, 2], drive)

    def test_known_network_only_borderless(self):
        self.cups.getPrinters.return_value.update({
            worker.CANON_QUEUE: {'device-uri': 'implicitclass://Canon_SELPHY_CP1500/',
                                 'printer-make-and-model': 'Canon Printer, driverless, 2.0.0'},
            'OtherNetwork': {'device-uri': 'implicitclass://OtherNetwork/',
                             'printer-make-and-model': 'Canon Printer, driverless, 2.0.0'},
        })
        self.cups.getPrinterAttributes.return_value.update({
            'media-supported': ['jpn_hagaki_100x148mm', worker.CANON_BORDERLESS],
            'printer-error-policy': 'abort-job',
        })
        with patch.object(worker, 'canon_present', return_value=True):
            self.assertEqual(worker.queues(self.cups), [worker.CANON_QUEUE, 'Test'])
            self.settings['queue'] = worker.CANON_QUEUE
            dialog.yesno.return_value = True
            self.launch([0], lambda w: w.keys('OK', 'OK', 'Back'))
            self.assertEqual(len(self.jobs), 1)
            self.assertEqual(self.jobs[0][2]['media'], worker.CANON_BORDERLESS)
            self.assertEqual(self.jobs[0][2]['PageSize'], 'Postcard.Borderless')
            self.assertFalse((picker.PROFILE / 'submission.pending').exists())
            self.cups.getPrinterAttributes.return_value['media-supported'] = ['jpn_hagaki_100x148mm']
            self.assertIn('error', worker.printer(self.cups, worker.CANON_QUEUE, 'postcard'))
            self.cups.getPrinterAttributes.return_value['media-supported'].append(worker.CANON_BORDERLESS)
            self.cups.getPrinterAttributes.return_value['printer-error-policy'] = 'retry-job'
            self.assertIn('error', worker.printer(self.cups, worker.CANON_QUEUE, 'postcard'))
        with patch.object(worker, 'canon_present', return_value=False):
            self.assertEqual(worker.queues(self.cups), ['Test'])

    def test_canon_discovery_exact_identity(self):
        uri, uuid = 'ipps://printer.example:443/ipp/print', 'synthetic-printer-id'
        valid = f'{uri}\t{uuid}\n'
        for result, expected in ((valid, True), (valid + valid, False),
                                 (valid.replace(uuid, 'unknown'), False),
                                 (valid.replace(uri, 'ipps://other.example/ipp/print'), False)):
            with patch.dict(os.environ, PHOTO_PRINT_IPPS=uri, PHOTO_PRINT_UUID=uuid), \
                    patch.object(worker.subprocess, 'run', return_value=SimpleNamespace(stdout=result)):
                self.assertEqual(worker.canon_present(), expected)

    def test_configured_wifi_in_printer_picker(self):
        self.settings.update(ipps='ipps://printer.example:443/ipp/print', uuid='demo-id')
        self.cups.getPrinters.return_value = {
            worker.CANON_QUEUE: {'device-uri': 'implicitclass://Canon_SELPHY_CP1500/',
                                 'printer-make-and-model': 'Canon Printer, driverless, 2.0.0'}}
        discovery = SimpleNamespace(stdout='ipps://printer.example:443/ipp/print\tdemo-id\n')

        def run(command, **kwargs):
            with patch.dict(os.environ, kwargs['env']), patch.object(worker.subprocess, 'run', return_value=discovery):
                return SimpleNamespace(stdout=worker.json.dumps(worker.queues(self.cups)))

        with patch.object(picker.subprocess, 'run', side_effect=run):
            self.assertEqual(self.run_worker('list'), [worker.CANON_QUEUE])
            self.settings['uuid'] = 'different-device'
            self.assertEqual(self.run_worker('list'), [])

    def test_unconfigured_wifi_is_not_offered(self):
        with patch.dict(os.environ, PHOTO_PRINT_IPPS='', PHOTO_PRINT_UUID=''), \
                patch.object(worker.subprocess, 'run') as discover:
            self.assertFalse(worker.canon_present())
            discover.assert_not_called()

    def test_lost_submission_response_blocks_reopen(self):
        self.settings['queue'] = 'Test'
        dialog.yesno.return_value = True
        original = picker.worker
        def response_lost(action, *args, **kwargs):
            if action == 'submit':
                original(action, *args, **kwargs)  # mocked CUPS received one job
                return {'error': 'Print not confirmed', 'uncertain': True}
            return original(action, *args, **kwargs)
        with patch.object(picker, 'worker', response_lost):
            self.launch([0], lambda w: w.keys('OK', 'OK', 'Back'))
            self.assertTrue((picker.PROFILE / 'submission.pending').exists())
            self.launch([0], lambda w: w.keys('OK', 'Back'))
            self.assertEqual(len(self.jobs), 1)
            self.assertIn('Earlier print status is uncertain', dialog.ok.call_args.args[1])
            self.assertEqual(dialog.yesno.call_count, 1)

    def test_generic_landscape(self):
        addon.getSettingBool.return_value = True
        dialog.yesno.return_value = True
        self.launch([0, 0], lambda w: w.keys('OK', 'Back'))
        _, data, options = self.jobs[0]
        self.assertEqual(options['media'], 'na_index-4x6_4x6in')
        self.assertEqual(options['orientation-requested'], '4')
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, (1800, 1200))

    def test_unavailable_printer_and_bad_media(self):
        self.cups.getPrinters.return_value.pop('Test')
        self.launch([0], lambda w: w.keys('OK', 'Back'))
        self.assertIn('No printer', dialog.ok.call_args.args[0])
        self.settings['queue'] = 'WiFi'
        self.launch([0], lambda w: w.keys('OK', 'Back'))
        self.assertIn('unavailable', dialog.ok.call_args.args[1])
        self.cups.getPrinters.return_value['WiFi'] = {'device-uri': 'usb://test'}
        self.cups.getPrinterAttributes.return_value['media-supported'] = ['A4']
        self.launch([0], lambda w: w.keys('OK', 'Back'))
        self.assertIn('paper', dialog.ok.call_args.args[1])
        dialog.yesno.assert_not_called()
        self.assertFalse(self.jobs)

    def test_bad_photo_cannot_print_previous(self):
        (self.card / 'Two.jpg').write_bytes(b'broken')
        self.launch([0], lambda w: w.keys('R', 'OK', 'Back'))
        self.assertIn('Cannot open', dialog.ok.call_args.args[1])
        self.assertNotIn('list', self.actions)

    @patch.object(media.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='photo.user'))
    def test_mount_filter(self, _account):
        table = ''.join(f'{i} 1 8:{i} / {path} rw - {fs} /dev/test rw\n' for i, (path, fs) in enumerate([
            (r'/media/photo.user/My\040Card', 'vfat'), ('/media/photo.user/Net', 'nfs'), ('/mnt/data', 'ext4'),
            ('/run/media/photo.user/SD', 'exfat'), ('/media/photo.user/Internal', 'ext4'),
            ('/media/other/Camera', 'vfat'), ('/media/photoXuser/Camera', 'vfat')]))
        with patch('builtins.open', return_value=io.StringIO(table)), patch.object(media, 'removable', lambda d: d != '8:4'):
            self.assertEqual(media.mounts(), {'0': '/media/photo.user/My Card', '3': '/run/media/photo.user/SD'})

    def test_unsafe_files_and_limits(self):
        (self.card / 'link.jpg').symlink_to(self.file)
        (self.card / 'loop').symlink_to(self.card)
        os.mkfifo(self.card / 'pipe.JPG')
        with (self.card / 'huge.jpg').open('wb') as f:
            f.truncate(media.MAX_BYTES + 1)
        deep = self.card / 'DCIM' / '100KODAK'
        deep.mkdir(parents=True)
        item = deep / 'photo.png'
        worker.sample(2).save(item)
        photos, limited = media.scan(self.sources)
        self.assertFalse(limited)
        self.assertEqual([p[2] for p in photos], [('DCIM', '100KODAK', 'photo.png'), ('One.JPG',)])
        item.unlink()
        item.symlink_to(self.file)
        with self.assertRaises(OSError):
            media.read_photo(photos[0])
        with self.assertRaises(ValueError):
            media.read_photo((self.mid, str(self.card), ('..', 'x.jpg')))
        self.assertEqual(media.scan({'-1': str(self.card)})[0], [])
        with patch.object(media, 'MAX_ENTRIES', 1):
            self.assertTrue(media.scan(self.sources)[1])

    def test_service_waits_for_modal_to_disappear(self):
        states = iter(['System.HasActiveModalDialog', 'System.HasVisibleModalDialog', None])
        opened = []

        def tick(seconds):
            state = next(states, 'abort')
            self.conditions = {state} if state else set()
            return state == 'abort'

        xbmc.Monitor.return_value.waitForAbort.side_effect = tick
        gui.drive = lambda w: (opened.append(self.conditions.copy()), w.keys('Back'))
        with patch.object(media, 'mounts', side_effect=[{}, self.sources, self.sources, self.sources]):
            runpy.run_path(str(ROOT / 'service.py'), run_name='__main__')
        self.assertEqual(opened, [set()])

    def test_service_defer_dismiss_reinsert(self):
        sequence = [{}, self.sources, self.sources, self.sources, {}, self.sources]
        xbmc.Monitor.return_value.waitForAbort.side_effect = [False] * 5 + [True]
        playing = iter([True, False, False, False, False])
        xbmc.Player.return_value.isPlaying.side_effect = lambda: next(playing)
        opened = []
        gui.drive = lambda w: (opened.append(w.photo.index), w.keys('Back'))
        with patch.object(media, 'mounts', side_effect=sequence):
            runpy.run_path(str(ROOT / 'service.py'), run_name='__main__')
        self.assertEqual(opened, [0, 0])
        dialog.yesno.assert_not_called()


if __name__ == '__main__':
    unittest.main()
