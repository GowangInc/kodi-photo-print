import xbmc
import xbmcgui

from media import mounts
from picker import launch, busy, SEEN


def watch():
    monitor = xbmc.Monitor()
    home = xbmcgui.Window(10000)
    previous = set(mounts())
    pending = set()
    home.setProperty('CameraPrint.Watcher', 'running')
    xbmc.log('Photo Print: camera media watcher started', xbmc.LOGINFO)
    try:
        while not monitor.waitForAbort(3):
            current = mounts()
            pending.intersection_update(current)
            pending.update(current.keys() - previous)
            previous = set(current)
            pending.difference_update(home.getProperty(SEEN).split())
            if pending and not busy():
                if launch({key: current[key] for key in pending}, automatic=True) is not False:
                    pending.clear()
    finally:
        home.clearProperty('CameraPrint.Watcher')


if __name__ == '__main__':
    watch()
