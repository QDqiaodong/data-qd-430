"""A synthetic eight-pixel bench run with an interrupted burst."""

import os
import struct
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from spectra import Spectrograph


def row(*band):
    return struct.pack('<8H', 400, 500, *band, 700, 800)


DARK = row(5, 6, 7, 8)
WEAK = row(3, 26, 17, 18)
BRIGHT = row(30, 31, 32, 33)


def interrupted_burst():
    yield 'C', WEAK
    os._exit(27)


def interrupt(path):
    child = subprocess.run([sys.executable, '-B', __file__, str(path)], timeout=10)
    if child.returncode != 27:
        raise RuntimeError(f'unexpected acquisition exit {child.returncode}')
    return child.returncode


def run(path):
    with closing(Spectrograph(path)) as camera, closing(Spectrograph(path)) as reader:
        camera.set_dark(DARK)
        with reader.snapshot():
            values = camera.capture([('A', WEAK), ('B', BRIGHT)])
            print('line counts', [v.counts for v in values])
            print('previous snapshot', reader.waiting())
        print('waiting', reader.waiting())
        print('acquisition exit', interrupt(path))
    with closing(Spectrograph(path)) as controller:
        print('reopened', controller.waiting())
        print('rescan', controller.dispatch())
        print('next', controller.dispatch())


if __name__ == '__main__':
    if len(sys.argv) == 2:
        with closing(Spectrograph(sys.argv[1])) as sensor:
            sensor.capture(interrupted_burst())
    else:
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory) / 'bench.sqlite')
