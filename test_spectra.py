import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from demo import BRIGHT, DARK, WEAK, interrupt, row
from spectra import Line, Spectrograph


class BenchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'bench.sqlite'
        self.camera = Spectrograph(self.path)
        self.addCleanup(self.camera.close)

    def test_dark_changes_only_future_counts(self):
        with self.assertRaisesRegex(RuntimeError, 'missing dark'):
            self.camera.capture([('A', WEAK)])
        self.camera.set_dark(DARK)
        self.assertEqual(self.camera.capture([('A', WEAK), ('B', BRIGHT)]),
                         [Line(1, 'A', 1, 40), Line(2, 'B', 1, 100)])
        self.camera.set_dark(row(6, 6, 7, 8))
        self.assertEqual(self.camera.capture([('B', BRIGHT)]), [Line(3, 'B', 2, 99)])
        self.assertEqual(self.camera.line(2), Line(2, 'B', 1, 100))
        self.assertEqual(self.camera.waiting(), [1, 3])

    def test_invalid_input_is_atomic(self):
        self.camera.set_dark(DARK)
        for bad in [('B', WEAK[:-1]), (' ', BRIGHT)]:
            with self.assertRaises(ValueError):
                self.camera.capture([('A', WEAK), bad])
            with self.assertRaises(KeyError):
                self.camera.line(1)
            self.assertEqual(self.camera.waiting(), [])
        with self.assertRaisesRegex(ValueError, 'settings mismatch'):
            Spectrograph(self.path, threshold=12)

    def test_snapshot_spans_two_commits(self):
        self.camera.set_dark(DARK)
        with closing(Spectrograph(self.path)) as reader:
            with reader.snapshot():
                self.camera.capture([('A', WEAK)])
                self.camera.capture([('B', WEAK)])
                with self.assertRaises(KeyError):
                    reader.line(1)
                self.assertEqual(reader.waiting(), [])
                with self.assertRaises(RuntimeError):
                    reader.dispatch()
            self.assertEqual(reader.waiting(), [1, 2])

    def test_exit_mid_burst_and_resume(self):
        self.camera.set_dark(DARK)
        self.camera.capture([('A', WEAK)])
        self.assertEqual(interrupt(self.path), 27)
        with closing(Spectrograph(self.path)) as reopened:
            self.assertEqual(reopened.waiting(), [1])
            with self.assertRaises(KeyError):
                reopened.line(2)
            self.assertEqual(reopened.capture([('C', WEAK)]), [Line(2, 'C', 1, 40)])
            self.assertEqual(reopened.dispatch().frame, 1)
            self.assertEqual(reopened.dispatch().frame, 2)
            self.assertIsNone(reopened.dispatch())

    def test_controllers_cannot_consume_the_same_request(self):
        self.camera.set_dark(DARK)
        self.camera.capture([('A', WEAK), ('B', WEAK)])
        ready = Barrier(2, timeout=8)

        def consume():
            with closing(Spectrograph(self.path)) as controller:
                ready.wait()
                return controller.dispatch().frame

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(consume) for _ in range(2)]
            self.assertEqual(sorted(f.result() for f in results), [1, 2])
        self.assertEqual(self.camera.waiting(), [])
