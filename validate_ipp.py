"""Run only under unshare -Urn with loopback up. No CUPS destinations."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import sys
import unittest

from PIL import Image
from test_camera import Camera, ROOT

URI = 'ipp://127.0.0.1:18631/ipp/print'
MEDIA = 'om_card_100x148mm'


class Loopback(Camera):
    def submit(self, name, path, title, options):
        request = self.spool / 'submit.test'
        request.write_text('''{
OPERATION Print-Job
GROUP operation-attributes-tag
ATTR charset attributes-charset utf-8
ATTR language attributes-natural-language en
ATTR uri printer-uri $uri
ATTR mimeMediaType document-format image/jpeg
ATTR boolean ipp-attribute-fidelity true
GROUP job-attributes-tag
ATTR keyword media $paper
ATTR enum orientation-requested $rotation
ATTR integer copies $count
FILE $filename
STATUS successful-ok
EXPECT job-id
}
{
OPERATION Get-Job-Attributes
GROUP operation-attributes-tag
ATTR charset attributes-charset utf-8
ATTR language attributes-natural-language en
ATTR uri printer-uri $uri
ATTR integer job-id $job-id
STATUS successful-ok
EXPECT media WITH-VALUE om_card_100x148mm
EXPECT orientation-requested WITH-VALUE 3
EXPECT copies WITH-VALUE 1
}
''')
        subprocess.run(['ipptool', '-T', '5', '-tv', '-f', str(path), '-d', 'paper=' + options['media'],
                        '-d', 'rotation=' + options['orientation-requested'], '-d', 'count=' + options['copies'],
                        URI, str(request)], check=True)
        return super().submit(name, path, title, options)


def main():
    namespace = os.readlink('/proc/self/ns/net')
    if len(sys.argv) == 1:
        os.execlp('unshare', 'unshare', '-Urnm', '--pid', '--fork', '--kill-child', '--mount-proc',
                  '--propagation', 'private', '--', sys.executable, '-B', __file__, namespace)
    if os.getpid() != 1 or namespace == sys.argv[1] or socket.if_nameindex() != [(1, 'lo')]:
        raise SystemExit('Requires a private network namespace with loopback only')
    subprocess.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
    # This CUPS build initializes Avahi even with -r off. Isolate both sockets
    # and processes: namespace teardown also terminates all sandbox children.
    subprocess.run(['mount', '-t', 'tmpfs', 'tmpfs', '/run'], check=True)
    Path('/run/test').mkdir(mode=0o700)
    os.environ.update(HOME='/run/test', XDG_RUNTIME_DIR='/run/test')
    # Only UID/GID 0 exists inside this user namespace. Give the private
    # Avahi process that identity in its own disposable mount view.
    for file, contents in [('passwd', 'avahi:x:0:0::/run:/bin/false'), ('group', 'avahi:x:0:')]:
        path = Path('/run', file)
        path.write_text(contents + '\n')
        subprocess.run(['mount', '--bind', str(path), '/etc/' + file], check=True)
    address = 'unix:path=/run/test-bus'
    os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = address
    bus = subprocess.Popen(['dbus-daemon', '--session', '--nofork', '--address=' + address,
                            '--print-address=1'], stdout=subprocess.PIPE)
    if not bus.stdout.readline():
        raise SystemExit('Private bus failed')
    subprocess.Popen(['avahi-daemon', '--no-drop-root', '--no-chroot', '--no-rlimits', '--no-proc-title'])
    subprocess.run(['gdbus', 'wait', '--system', '--timeout', '3', 'org.freedesktop.Avahi'], check=True)
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as temp:
        spool = Path(temp)
        config = spool / 'printer.conf'
        config.write_text(f'ATTR keyword media-supported {MEDIA}\nATTR keyword media-default {MEDIA}\n'
                          'ATTR mimeMediaType document-format-supported image/jpeg,application/octet-stream\n'
                          'ATTR enum orientation-requested-supported 3,4,5,6\n')
        env = dict(os.environ, HOME=temp, TMPDIR=temp, XDG_CONFIG_HOME=temp)
        process = subprocess.Popen(['/usr/sbin/ippeveprinter', '-r', 'off', '-n', 'localhost', '-p', '18631',
                                    '-k', '-d', temp, '-a', str(config), 'Photo Test'], env=env)
        try:
            query = spool / 'media.test'
            query.write_text('''{
OPERATION Get-Printer-Attributes
GROUP operation-attributes-tag
ATTR charset attributes-charset utf-8
ATTR language attributes-natural-language en
ATTR uri printer-uri $uri
ATTR keyword requested-attributes media-supported,orientation-requested-supported
STATUS successful-ok
EXPECT media-supported WITH-VALUE om_card_100x148mm
EXPECT orientation-requested-supported WITH-VALUE 3
}
''')
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise SystemExit('Emulator exited before submission')
            subprocess.run(['ipptool', '-T', '5', '-t', URI, str(query)], check=True, env=env)
            case = Loopback('test_camera_confirm_cancel_and_remember')
            case.spool = spool
            result = unittest.TextTestRunner().run(unittest.TestSuite([case]))
            if not result.wasSuccessful():
                raise SystemExit(1)
            retained, = list(spool.glob('*.jpg'))
            assert retained.read_bytes() == case.jobs[0][1]
            with Image.open(retained) as photo:
                assert photo.size == (1200, 1776)
            shutil.copyfile(retained, ROOT.parent / 'validated-postcard.jpg')
            print('One retained portrait, 1200 × 1776, identical to preview')
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == '__main__':
    main()
