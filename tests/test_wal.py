"""Small deterministic checks for the fixed-count WAL drill, not timing thresholds."""

from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import capacity, wal
from yonder.server import GuildServer
from yonder.store import connect


@contextmanager
def checkpoint_each_write(directory, *, readonly=False):
    with connect(directory, readonly=readonly) as db:
        if not readonly:
            db.execute('PRAGMA wal_autocheckpoint=1')
        yield db


def serial_server(directory):
    # Don't let ordinary paging race the checkpoint in this test. Only the
    # extra snapshot can prevent the next write from restarting the WAL.
    app = GuildServer(directory)
    app.readers = app.writer
    return app


class WalDrill(unittest.TestCase):
    def test_restart_after_snapshot_release(self):
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(capacity, 'connect', checkpoint_each_write),
              patch.object(wal, 'GuildServer', serial_server)):
            for pinned in (False, True):
                with self.subTest(pinned=pinned):
                    report = wal.drill(Path(tmp) / str(pinned), posts=3, pin_reader=pinned, history=1)
                    stats = report['write_connection']
                    self.assertEqual(stats['autocheckpoint_pages'], 1)
                    self.assertEqual((stats['opens'], stats['requests']), (1, 13))
                    self.assertEqual(report['first']['restart_posts'], [] if pinned else [2, 3])
                    self.assertEqual(report['second']['restart_posts'], [2, 3] if pinned else [1, 2, 3])
                    for phase in ('first', 'second'):
                        latency = report[phase]['commit_ms']
                        self.assertEqual(latency['count'], 3)
                        self.assertEqual(latency['p99'], latency['max'])
                        self.assertGreater(report[phase]['wal_end_bytes'], 0)
                    self.assertEqual(stats['wal_end_bytes'], report['second']['wal_end_bytes'])
                    self.assertEqual(stats['wal_closed_bytes'], 0)
                    self.assertGreaterEqual(stats['shutdown_close_ms'], 0)
