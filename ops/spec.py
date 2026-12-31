"""Negative recovery checks and gateway monitoring boundaries. No services needed."""

import io, json, os, tarfile, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from . import status, recovery


class Safeguards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.file = self.work / "status"
        env = patch.dict(os.environ, GATEWAY_STATUS=str(self.file))
        env.start()
        self.addCleanup(env.stop)
        self.ok = dict(
            timestamp=999,
            delivery=999,
            redis=True,
            jasmin=True,
            rabbitmq=True,
            simulator=True,
        )

    def reading(self, **kw):
        self.file.write_text(json.dumps(dict(self.ok, **kw)))
        with patch("time.time", return_value=1000):
            return status.gateway()

    def test_all_current(self):
        self.assertTrue(all(self.reading().values()))

    def test_late_receipts(self):
        self.assertEqual(
            [k for k, v in self.reading(delivery=280).items() if not v], ["receipts"]
        )

    def test_malformed(self):
        self.file.write_text("{")
        self.assertFalse(any(status.gateway().values()))

    def test_future_clock(self):
        self.assertFalse(any(self.reading(timestamp=1002).values()))

    def test_stopped_redis(self):
        self.assertFalse(self.reading(redis=False)["redis"])

    def test_false_string(self):
        self.assertFalse(self.reading(jasmin="false")["jasmin"])

    def bad(self, filename, kind=tarfile.REGTYPE, repeat=1):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for _ in range(repeat):
                entry = tarfile.TarInfo(filename)
                entry.type = kind
                t.addfile(entry)
        buf.seek(0)
        with self.assertRaises(ValueError):
            recovery.unpack(self.work, buf)

    def test_relative_escape(self):
        self.bad("portal/db/../../outside")
        self.assertFalse((self.work / "outside").exists())

    def test_absolute(self):
        self.bad(str(self.work / "extra"))

    def test_link(self):
        self.bad("portal/db/link", tarfile.SYMTYPE)

    def test_unexpected(self):
        self.bad("portal/extra")

    def test_duplicate(self):
        self.bad("portal/desk.key", repeat=2)

    def test_key_damage(self):
        for key in recovery.FILES:
            (self.work / key).write_text("synthetic")
        (self.work / "keys.json").write_text(json.dumps(recovery.keys(self.work)))
        (self.work / "desk.key").write_text("changed")
        with self.assertRaisesRegex(ValueError, "inventory"):
            recovery.verify(self.work)
