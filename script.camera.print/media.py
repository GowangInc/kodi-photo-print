import os
import pwd
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path

MAX_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 10000
MAX_PHOTOS = 1000


def removable(device):
    node = Path('/sys/dev/block', device).resolve(strict=True)
    for parent in (node, *node.parents):
        if re.fullmatch(r'usb\d+', parent.name):
            return True
        flag = parent / 'removable'
        if flag.is_file() and flag.read_text().strip() == '1':
            return True
    return False


def mounts():
    found = {}
    username = re.escape(pwd.getpwuid(os.getuid()).pw_name)
    with open('/proc/self/mountinfo', errors='surrogateescape') as table:
        for line in table:
            fields = line.split()
            mid, _, device, root, path = fields[:5]
            if root != '/' or not re.fullmatch(rf'/(?:run/)?media/{username}/[^/]+', path):
                continue
            if fields[fields.index('-') + 1] not in ('vfat', 'exfat', 'ntfs3', 'ext4', 'msdos'):
                continue
            try:
                if removable(device):
                    found[mid] = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), path)
            except OSError:
                continue  # unplugged during enumeration
    return found


@contextmanager
def pinned(mid, path, parts):
    # O_PATH lets us reject devices, FIFOs and links before opening for I/O.
    fd = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in (None, *parts):
            if part is not None:
                if part in ('', '.', '..') or '/' in part:
                    raise ValueError('Unsafe component')
                child = os.open(part, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            with open(f'/proc/self/fdinfo/{fd}') as info:
                if not any(line.split() == ['mnt_id:', mid] for line in info):
                    raise OSError('Mount changed')
            meta = os.fstat(fd)
            if not (stat.S_ISDIR(meta.st_mode) or stat.S_ISREG(meta.st_mode)):
                raise OSError('Not a photo or directory')
        yield f'/proc/self/fd/{fd}', meta
    finally:
        os.close(fd)


def eligible(meta):
    return stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= MAX_BYTES


def scan(sources):
    photos = []
    left = MAX_ENTRIES
    deadline = time.monotonic() + 5
    pending = [(mid, path, ()) for mid, path in sources.items()]
    while pending:
        if time.monotonic() > deadline:
            return sorted(photos), True
        mid, path, parts = pending.pop()
        try:
            with pinned(mid, path, parts) as (directory, meta):
                if not stat.S_ISDIR(meta.st_mode):
                    continue
                with os.scandir(directory) as entries:
                    for entry in entries:
                        left -= 1
                        if left < 0 or len(photos) >= MAX_PHOTOS or time.monotonic() > deadline:
                            return sorted(photos), True
                        name = entry.name
                        if name.startswith('.') or not name.isprintable():
                            continue
                        item = mid, path, parts + (name,)
                        try:
                            with pinned(*item) as (_, meta):
                                if stat.S_ISDIR(meta.st_mode) and len(parts) < 6:
                                    pending.append(item)
                                elif eligible(meta) and name.lower().endswith(('.jpg', '.jpeg', '.png')):
                                    photos.append(item)
                        except OSError:
                            continue
        except OSError:
            continue
    return sorted(photos), False


def read_photo(item):
    with pinned(*item) as (path, meta):
        if not eligible(meta):
            raise OSError('Photo unavailable')
        with open(path, 'rb') as stream:
            data = stream.read(meta.st_size + 1)
        if len(data) != meta.st_size:
            raise OSError('Photo changed')
        return data
