"""Single-detector line spectroscopy with a fixed extraction band."""

import sqlite3
import struct
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    frame: int
    target: str
    dark: int
    counts: int


SCHEMA = """
CREATE TABLE IF NOT EXISTS detector (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    pixels INTEGER NOT NULL, lo INTEGER NOT NULL, hi INTEGER NOT NULL,
    threshold INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS darks (
    id INTEGER PRIMARY KEY, samples BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS frames (
    frame INTEGER PRIMARY KEY, target TEXT NOT NULL, samples BLOB NOT NULL,
    dark INTEGER NOT NULL REFERENCES darks(id), counts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS followups (
    frame INTEGER PRIMARY KEY REFERENCES frames(frame),
    sent INTEGER NOT NULL DEFAULT 0 CHECK (sent IN (0, 1))
);
CREATE INDEX IF NOT EXISTS waiting ON followups(frame) WHERE sent = 0;
"""


class Spectrograph:
    """Use one instance per connection. The detector geometry is permanent."""

    def __init__(self, path, *, pixels=8, lo=2, hi=6, threshold=100):
        config = (pixels, lo, hi, threshold)
        if not all(type(n) is int for n in config):
            raise ValueError("integer detector settings required")
        if not (0 <= lo < hi <= pixels <= 65536 and 0 <= threshold < 2**63):
            raise ValueError("invalid detector settings")
        self.db = sqlite3.connect(path, isolation_level=None)
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            if self.db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise ValueError("a WAL-capable database file is required")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript(SCHEMA)
            with self._transaction(write=True):
                self.db.execute("INSERT OR IGNORE INTO detector VALUES (1,?,?,?,?)", config)
                stored = self.db.execute("SELECT pixels,lo,hi,threshold FROM detector").fetchone()
                if stored != config:
                    raise ValueError("detector settings mismatch")
        except BaseException:
            self.db.close()
            raise
        self._row = struct.Struct(f"<{pixels}H")
        self._band = range(lo, hi)
        self.threshold = threshold

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self, *, write):
        if self.db.in_transaction:
            raise RuntimeError("connection already in use")
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _unpack(self, samples):
        if not isinstance(samples, bytes) or len(samples) != self._row.size:
            raise ValueError(f"expected {self._row.size} bytes")
        return self._row.unpack(samples)

    def set_dark(self, samples: bytes) -> int:
        self._unpack(samples)
        with self._transaction(write=True):
            return self.db.execute("INSERT INTO darks(samples) VALUES (?)", (samples,)).lastrowid

    def capture(self, exposures) -> list[Line]:
        """Commit one burst under one reference, including requests to repeat weak lines."""
        result = []
        with self._transaction(write=True):
            ref = self.db.execute("SELECT id,samples FROM darks ORDER BY id DESC LIMIT 1").fetchone()
            if ref is None:
                raise RuntimeError("missing dark frame")
            dark_id, dark = ref[0], self._unpack(ref[1])
            for target, raw in exposures:
                if not isinstance(target, str) or not target.strip():
                    raise ValueError("missing target")
                values = self._unpack(raw)
                counts = sum(max(0, values[i] - dark[i]) for i in self._band)
                frame = self.db.execute(
                    "INSERT INTO frames(target,samples,dark,counts) VALUES (?,?,?,?)",
                    (target, raw, dark_id, counts),
                ).lastrowid
                if counts < self.threshold:
                    self.db.execute("INSERT INTO followups(frame) VALUES (?)", (frame,))
                result.append(Line(frame, target, dark_id, counts))
        return result

    def line(self, frame: int) -> Line:
        row = self.db.execute(
            "SELECT frame,target,dark,counts FROM frames WHERE frame=?", (frame,)
        ).fetchone()
        if row is None:
            raise KeyError(frame)
        return Line(*row)

    @contextmanager
    def snapshot(self):
        """Pin observations on this connection until the caller leaves the block."""
        with self._transaction(write=False):
            self.db.execute("SELECT id FROM detector").fetchone()
            yield self

    def waiting(self) -> list[int]:
        rows = self.db.execute("SELECT frame FROM followups WHERE sent=0 ORDER BY frame")
        return [row[0] for row in rows]

    def dispatch(self) -> Line | None:
        """Consume one rescan request. External delivery is the caller's responsibility."""
        with self._transaction(write=True):
            first = self.db.execute(
                "SELECT frame FROM followups WHERE sent=0 ORDER BY frame LIMIT 1"
            ).fetchone()
            if first is None:
                return None
            self.db.execute("UPDATE followups SET sent=1 WHERE frame=?", first)
            return self.line(first[0])
