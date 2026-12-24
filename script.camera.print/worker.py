"""Run with system Python, not Kodi's embedded interpreter."""
import io
import json
import os
import re
import subprocess
import sys

from layouts import LAYOUTS
from media import read_photo


def sample(index):
    from PIL import Image, ImageDraw

    sizes = [(1200, 600), (640, 960), (900, 900)]
    w, h = sizes[int(index)]
    image = Image.new('RGB', (w, h), ['#86daf7', '#feb98c', '#827abc'][int(index)])
    draw = ImageDraw.Draw(image)
    draw.ellipse((w*.65, h*.1, w*.85, h*.1+w*.2), fill='#ffe174')
    for x, y, color in [(.25, .26, '#366680'), (.66, .42, '#257e76')]:
        draw.polygon([(w*(x-.5), h), (w*x, h*y), (w*(x+.5), h)], fill=color)
    draw.rectangle((0, h*.78, w, h), fill='#15516b')
    draw.polygon([(w*.1, h*.85), (w*.3, h*.85), (w*.25, h*.92), (w*.15, h*.92)], fill='#ff7059')
    draw.polygon([(w*.2, h*.62), (w*.2, h*.83), (w*.1, h*.83)], fill='white')
    return image


def load_photo(inputs, index):
    from PIL import Image, ImageOps

    if not inputs:
        return sample(index)
    data = read_photo(inputs[str(index)])
    source = Image.open(io.BytesIO(data), formats=('JPEG', 'PNG'))
    with source:
        if source.width * source.height > 36000000 or max(source.size) > 16000:
            raise ValueError('Too many pixels')
        source.draft('RGB', (1800, 1800))
        photo = ImageOps.exif_transpose(source)
        if photo.has_transparency_data:
            rgba = photo.convert('RGBA')
            photo = Image.new('RGB', rgba.size, 'white')
            photo.paste(rgba, mask=rgba.getchannel('A'))
        else:
            photo = photo.convert('RGB')
        return photo


def render(sheet, paper, target):
    from PIL import Image, ImageDraw, ImageOps

    inputs, slots = json.load(sys.stdin.buffer)
    cols, rows = LAYOUTS[sheet]
    if len(slots) != cols * rows:
        raise ValueError('Incomplete sheet')
    height = 1776 if paper == 'postcard' else 1800
    width = 1200
    film = sheet == 'Funreels'
    page = Image.new('RGB', (width, height), '#202127' if film else 'white')
    cell_w, cell_h = width // cols, height // rows
    pad_x, pad_y = (60, 28) if film else (0, 0)
    size = (cell_w - 2 * pad_x, cell_h - 2 * pad_y)
    # Group repeated slots so only one full-resolution original is live at a time.
    groups = {}
    for i, slot in enumerate(slots):
        groups.setdefault(slot['index'], []).append((i, slot))
    for index, cells in groups.items():
        with load_photo(inputs, index) as source:
            tiles = {}
            for i, slot in cells:
                turns = slot['turns']
                key = turns, slot['layout'], slot['x'], slot['y']
                if key not in tiles:
                    photo = source.rotate(-90 * turns, expand=True) if turns else source
                    if len(slots) == 1 and photo.width > photo.height:
                        page = Image.new('RGB', (height, width), 'white')
                        size = page.size
                    if slot['layout'] == 'Fill':
                        tile = ImageOps.fit(photo, size, method=Image.Resampling.LANCZOS,
                                            centering=(slot['x'] / 4, slot['y'] / 4))
                    else:
                        tile = ImageOps.pad(photo, size, method=Image.Resampling.LANCZOS, color='white')
                    tiles[key] = tile
                    del photo
                page.paste(tiles[key], (i % cols * cell_w + pad_x, i // cols * cell_h + pad_y))
    draw = ImageDraw.Draw(page)
    if film:
        for x in (18, 558, 618, 1158):
            for y in range(22, height - 36, 60):
                draw.rounded_rectangle((x, y, x + 24, y + 32), radius=5, fill='white')
    if len(slots) > 1:
        # Cut apart the two reels, never the frames inside each strip.
        if cols == 2:
            draw.line((600, 0, 600, height), fill='white', width=6)
        if not film:
            for y in range(cell_h, height, cell_h):
                draw.line((0, y, width, y), fill='white', width=6)
    dpi = 305 if paper == 'postcard' else 300
    page.save(target, 'JPEG', quality=95, dpi=(dpi, dpi))
    return page.size


# A queue name alone is not enough. Require the configured IPPS target and
# printer UUID to match one unique discovery result before offering Wi-Fi.
CANON_QUEUE = 'Canon_SELPHY_CP1500'
CANON_BORDERLESS = 'om_postcard-borderless_100x148mm'


def canon_present():
    uri = os.environ.get('PHOTO_PRINT_IPPS', '').strip().lower()
    uuid = os.environ.get('PHOTO_PRINT_UUID', '').strip().lower()
    if not uri.startswith('ipps://') or not uuid:
        return False
    command = ['/usr/bin/ippfind', '-4', '-T', '2', '_ipps._tcp',
               '--literal-name', 'Canon SELPHY CP1500', '--exec',
               '/usr/bin/printf', '%s\t%s\n', '{}', '{txt_UUID}', ';']
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=7, check=True)
        lines = [line.lower() for line in result.stdout.splitlines() if line.strip()]
        return lines == [f'{uri}\t{uuid}']
    except (OSError, subprocess.SubprocessError):
        return False


def queues(connection):
    allowed = []
    for name, attrs in connection.getPrinters().items():
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,127}', name) or attrs.get('printer-type', 0) & 3:
            continue
        uri = attrs.get('device-uri', '')
        if uri.startswith('usb://'):
            allowed.append(name)
        elif (name == CANON_QUEUE and uri == f'implicitclass://{CANON_QUEUE}/'
              and attrs.get('printer-make-and-model', '').startswith('Canon Printer, driverless,')
              and canon_present()):
            allowed.append(name)
    return sorted(allowed)


def printer(connection, name, paper, target=None, expected=None, orientation=None):
    if name not in queues(connection):
        return {'error': 'Printer unavailable. Check the local CUPS queue and Wi-Fi.'}
    attrs = connection.getPrinterAttributes(name)
    if not attrs.get('printer-is-accepting-jobs') or attrs.get('printer-state') == 5:
        return {'error': 'Printer stopped or not accepting jobs. Check CUPS.'}
    network = name == CANON_QUEUE
    if network and attrs.get('printer-error-policy') != 'abort-job':
        return {'error': 'Printer retry policy changed. Ask an adult to check CUPS before printing.'}
    supported = attrs.get('media-supported', [])
    if isinstance(supported, str):
        supported = [supported]
    suffix = '_100x148mm' if paper == 'postcard' else '_4x6in'
    if network and paper == 'postcard':
        # Fail closed instead of silently changing to the bordered medium.
        media = CANON_BORDERLESS if CANON_BORDERLESS in supported else None
    else:
        media = next((m for m in supported if m.lower().endswith(suffix)
                      or (paper == 'generic' and m.lower() == '4x6')), None)
    if not media or (target and media != expected):
        return {'error': 'Matching paper not advertised. Check paper size and printer settings.'}
    if not target:
        return {'media': media}
    options = {
        'media': media, 'copies': '1', 'print-scaling': 'fit', 'fit-to-page': 'true',
        'orientation-requested': str(orientation),
        'sides': 'one-sided', 'number-up': '1', 'job-sheets': 'none,none',
    }
    if network and paper == 'postcard':
        options['PageSize'] = 'Postcard.Borderless'
    job = connection.printFile(name, target, 'Camera print', options)
    if job <= 0:
        raise RuntimeError('Job not acknowledged')
    return {'job': job}


def main(action, *args):
    if action == 'render':
        return render(*args)
    import cups
    connection = cups.Connection(host='/run/cups/cups.sock')
    if action == 'list':
        return queues(connection)
    if (action, len(args)) in (('check', 2), ('submit', 5)):
        return printer(connection, *args)
    raise ValueError('Unknown request')


if __name__ == '__main__':
    print(json.dumps(main(*sys.argv[1:])))
