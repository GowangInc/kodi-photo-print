from dataclasses import dataclass, replace
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from layouts import LAYOUTS, positions
from media import scan

ADDON = xbmcaddon.Addon('script.camera.print')
ROOT = ADDON.getAddonInfo('path')
PROFILE = Path(xbmcvfs.translatePath(ADDON.getAddonInfo('profile')))
SEEN = 'CameraPrint.Seen'
TITLE = 'Photo Print'


def busy():
    return xbmc.Player().isPlaying() or xbmc.getCondVisibility(
        'System.HasActiveModalDialog | System.HasVisibleModalDialog | '
        'System.ScreenSaverActive | Player.HasMedia')


def worker(action, *args, data=b''):
    command = ['/usr/bin/python3', '-BEs', os.path.join(ROOT, 'worker.py'), action, *map(str, args)]
    env = None
    if action != 'render':
        env = dict(os.environ, PHOTO_PRINT_IPPS=ADDON.getSettingString('ipps'),
                   PHOTO_PRINT_UUID=ADDON.getSettingString('uuid'))
    try:
        result = subprocess.run(command, input=data, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        if action == 'render':
            message = 'Cannot open this photo. Try another picture.'
        elif action == 'submit':
            message = 'Print not confirmed. Check the CUPS queue before trying again.'
        else:
            message = 'Cannot reach local printing. Check CUPS and Python printer support.'
        return {'error': message, 'uncertain': action == 'submit'}


def choose_printer():
    dialog = xbmcgui.Dialog()
    names = worker('list')
    if isinstance(names, dict):
        dialog.ok(TITLE, names['error'])
    elif not names:
        dialog.ok('No printer found', 'Check the USB printer or set the SELPHY address and UUID in the add-on settings. You can still preview photos.')
    else:
        choice = dialog.select('Choose printer', names)
        if choice >= 0:
            ADDON.setSettingString('queue', names[choice])
            return names[choice]
    return ''


@dataclass
class Photo:
    index: int
    layout: str = 'Fill'
    turns: int = 0
    x: int = 2
    y: int = 2


class Preview(xbmcgui.WindowXMLDialog):
    def start(self, photos, folder, limited):
        self.photos = photos
        self.demo = photos is None
        self.count = 3 if self.demo else len(photos)
        self.paper = 'generic' if ADDON.getSettingBool('generic') else 'postcard'
        self.size = '4 × 6 inches' if self.paper == 'generic' else '100 × 148 mm'
        self.locked = False
        self.folder = Path(folder)
        self.limited = limited
        self.slot = self.serial = 0
        self.sheet = 'Full photo'
        self.slots = [Photo(0)]
        self.page = None
        self.moving = False
        self.doModal()

    @property
    def photo(self):
        return self.slots[self.slot]

    def choose_layout(self):
        names = list(LAYOUTS)
        labels = ['Full photo', 'Bookmarks • two long strips', 'Funreels • two filmstrips of three',
                  'Split • two half sheets', 'Four photos • 2 × 2', 'Eight minis • 2 × 4']
        choice = xbmcgui.Dialog().select('Print layout', labels, preselect=names.index(self.sheet))
        if choice < 0 or names[choice] == self.sheet:
            return
        self.sheet = names[choice]
        count = len(positions(self.sheet))
        current = self.photo
        if count == 1:
            self.slots = [current]
        else:
            self.slots = self.slots[:count]
            self.slots.extend(replace(current) for _ in range(count - len(self.slots)))
        self.slot = min(self.slot, count - 1)
        self.render()

    def choose_slot(self):
        labels = [f'{i + 1}. {where}  •  Photo {photo.index + 1}'
                  for i, (where, photo) in enumerate(zip(positions(self.sheet), self.slots))]
        choice = xbmcgui.Dialog().select('Choose a slot • Left / Right changes its photo',
                                         labels, preselect=self.slot)
        if choice >= 0:
            self.slot = choice
            self.labels()

    def onInit(self):
        self.getControl(107).setVisible(False)
        self.getControl(106).setVisible(not self.demo)
        self.getControl(100).setLabel('Print (demo)' if self.demo else 'Print')
        self.setFocusId(100)
        self.render()

    def labels(self):
        mode = 'DEMO' if self.demo else 'Camera'
        limit = ' (partial scan)' if self.limited else ''
        photo = self.photo
        self.getControl(10).setLabel(f'{mode}   {photo.index+1} / {self.count}{limit}     {self.sheet}     {self.size}     {photo.layout}')
        self.getControl(108).setLabel(f'Layout: {self.sheet}')
        self.getControl(109).setVisible(len(self.slots) > 1)
        self.getControl(109).setLabel(f'Slot {self.slot+1}: {positions(self.sheet)[self.slot]}')
        self.getControl(103).setLabel('Fill • crop edges' if photo.layout == 'Fit' else 'Fit • whole photo')
        self.getControl(104).setVisible(photo.layout == 'Fill')
        if not self.page:
            hint = self.error + '    Left / Right: change photo    Back: close'
        elif self.locked:
            hint = 'Move with the arrows before printing again.    Back: close'
        elif self.moving:
            hint = 'Use the arrows to move the crop.    OK: done    Back: undo move'
        else:
            printer = 'Save only' if self.demo else ADDON.getSettingString('queue') or 'No printer selected'
            if len(self.slots) > 1:
                hint = 'OK on Slot: choose frame     Left / Right: change its photo     Up / Down: choose     Back: close'
            else:
                hint = f'Left / Right: change photo     Up / Down: choose     Back: close     |     {printer[:32]}'
        self.getControl(12).setLabel(hint)

    def render(self):
        self.serial += 1
        target = self.folder / f'page-{self.serial}.jpg'
        # Only pass selected mount descriptors over stdin. The worker pins each
        # source again and does not return a page if any slot fails.
        inputs = {p.index: self.photos[p.index] for p in self.slots} if not self.demo else {}
        request = json.dumps([inputs, [vars(p) for p in self.slots]]).encode()
        result = worker('render', self.sheet, self.paper, target, data=request)
        old = self.page
        self.page = None
        if isinstance(result, dict):
            self.error = result['error']
            self.getControl(11).setImage('', False)
        else:
            self.page = target
            self.orientation = 4 if result[0] > result[1] else 3
            self.getControl(11).setImage(str(target), False)
        if old:
            old.unlink(missing_ok=True)
        self.labels()

    def crop(self, active):
        self.moving = active
        self.getControl(107).setVisible(active)
        self.getControl(50).setVisible(not active)
        self.setFocusId(107 if active else 104)
        self.labels()

    def onAction(self, action):
        key = action.getId()
        if self.locked and key in (1, 2, 3, 4):
            self.locked = False
            self.labels()
        if key in (10, 92):
            if self.moving:
                self.photo.x, self.photo.y = self.original
                self.crop(False)
                self.render()
            else:
                self.close()
        elif self.moving and key in (1, 2, 3, 4):
            dx, dy = {1: (-1, 0), 2: (1, 0), 3: (0, -1), 4: (0, 1)}[key]
            self.photo.x = max(0, min(4, self.photo.x + dx))
            self.photo.y = max(0, min(4, self.photo.y + dy))
            self.render()
        elif key in (1, 2) and self.count > 1:
            self.slots[self.slot] = Photo((self.photo.index + (1 if key == 2 else -1)) % self.count)
            self.setFocusId(109 if len(self.slots) > 1 else 100)
            self.render()

    def onClick(self, control):
        if control == 100 and not self.locked:
            self.print_page()
            self.labels()
        elif control == 108:
            self.choose_layout()
        elif control == 109:
            self.choose_slot()
        elif control == 106:
            choose_printer()
            self.labels()
        elif control == 104:
            self.original = self.photo.x, self.photo.y
            self.crop(True)
        elif control == 107:
            self.crop(False)
        elif control in (101, 102, 103, 105):
            if control == 105:
                self.slots[self.slot] = Photo(self.photo.index)
            elif control == 103:
                self.photo.layout = 'Fill' if self.photo.layout == 'Fit' else 'Fit'
            else:
                self.photo.turns = (self.photo.turns + (1 if control == 102 else -1)) % 4
            self.photo.x = self.photo.y = 2
            self.render()

    def print_page(self):
        dialog = xbmcgui.Dialog()
        if not self.page:
            dialog.ok(TITLE, self.error)
            return
        if self.demo:
            self.locked = True
            if dialog.yesno(f'Demo • one copy • {self.size}', 'Save this preview? No paper will print.',
                            nolabel='Cancel', yeslabel='Save'):
                try:
                    with tempfile.NamedTemporaryFile(dir=PROFILE, delete=False) as output:
                        with self.page.open('rb') as source:
                            shutil.copyfileobj(source, output)
                    os.replace(output.name, PROFILE / 'demo-print.jpg')
                except OSError:
                    dialog.ok(TITLE, 'Could not save the demo. Check free space.')
                    return
                dialog.notification('Demo saved', 'demo-print.jpg')
            return
        pending = PROFILE / 'submission.pending'
        if pending.exists():
            dialog.ok(TITLE, 'Earlier print status is uncertain. Ask an adult to check the CUPS queue before another print.')
            return
        name = ADDON.getSettingString('queue') or choose_printer()
        if not name:
            return
        check = worker('check', name, self.paper)
        if 'error' in check:
            dialog.ok(TITLE, check['error'])
            return
        self.locked = True
        if not dialog.yesno('Print one sheet?', f'{self.sheet} • {self.size} • Printer: {name}', nolabel='Cancel', yeslabel='Print'):
            return
        # No blind re-submit after an unknown response, including app close or
        # restart. A successful job or definite pre-submit rejection clears this
        # marker; an adult must inspect CUPS and manually clear an uncertain one.
        try:
            with pending.open('x') as marker:
                marker.write(name + '\n')
                marker.flush()
                os.fsync(marker.fileno())
        except OSError:
            dialog.ok(TITLE, 'Cannot safely start another print. Ask an adult to check the CUPS queue.')
            return
        result = worker('submit', name, self.paper, self.page, check['media'], self.orientation)
        if not result.get('uncertain'):
            pending.unlink(missing_ok=True)
        if 'error' in result:
            dialog.ok(TITLE, result['error'])
        else:
            dialog.notification(TITLE, f"Sent to printer • job {result['job']}")


def launch(sources, automatic=False):
    PROFILE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (PROFILE / 'picker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        choice = 0
        if not automatic:
            choice = xbmcgui.Dialog().select(TITLE, ['Camera or SD card', 'Demo • sample photos', 'Choose printer'])
            if choice == 2:
                choose_printer()
                return
            if choice not in (0, 1):
                return
        if choice == 0:
            photos, limited = scan(sources)
            if automatic and busy():
                return False
            xbmcgui.Window(10000).setProperty(SEEN, ' '.join(sources))
            if not photos:
                if not automatic:
                    xbmcgui.Dialog().ok(TITLE, 'No readable photos found. Connect a mounted USB camera or SD card with JPEG or PNG photos.')
                return
        else:
            photos, limited = None, False
        with tempfile.TemporaryDirectory(dir=PROFILE) as folder:
            window = Preview('Preview.xml', ROOT, 'Default', '1080i')
            window.start(photos, folder, limited)
            del window
