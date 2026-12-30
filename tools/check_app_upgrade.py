"""Offline tests for release validation, data snapshots and interrupted upgrades."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import app_upgrade, update_boot, update_download, update_package, update_storage, updates
from core.update_package import UpdateError


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.data = self.home / "我的 资料"
        self.data.mkdir()
        self.folder = update_boot.storage(self.home)
        self.folder.mkdir(parents=True)
        self.job = uuid4().hex
        self.commit = "a" * 40
        self.archive = self.home / "app.zip"

    def build(self):
        files = update_package.REQUIRED | {".python-version"}
        tree = io.BytesIO()
        with zipfile.ZipFile(tree, "w") as z:
            z.comment = self.commit.encode()
            for name in files:
                b = (ROOT / name).read_bytes()
                if name == "core/updates.py":
                    b = b.replace(updates.ARCHIVE_SHA.encode(), self.commit.encode())
                z.writestr(name, b)
        update_package.package(tree.getvalue(), updates.VERSION, self.commit, self.archive)

    def test_contents(self):
        self.build()
        installed = self.home / "working"
        commit = update_package.unpack(self.archive, installed, updates.VERSION, ROOT)
        self.assertEqual(commit, self.commit)
        self.assertEqual((installed / "run.py").read_bytes(), (ROOT / "run.py").read_bytes())
        (installed / "requirements.txt").write_bytes(b"different dependencies")
        with self.assertRaisesRegex(UpdateError, "运行环境"):
            update_package.unpack(self.archive, self.home / "incompatible", updates.VERSION, installed)
        with self.assertRaises(UpdateError):
            update_package.unpack(self.archive, self.home / "mismatch", "9.9.9", ROOT)
        damaged = self.home / "damaged.zip"
        with zipfile.ZipFile(self.archive) as z, zipfile.ZipFile(damaged, "w") as out:
            for name in z.namelist():
                out.writestr(name, b"changed" if name == "run.py" else z.read(name))
        with self.assertRaisesRegex(UpdateError, "校验"):
            update_package.unpack(damaged, self.home / "invalid", updates.VERSION, ROOT)
        self.assertFalse((self.home / "invalid").exists())

    def test_file_boundaries(self):
        for name in ("core/../../config.local.json", "tools/../run.py", "core/a:stream", "core/a\\b",
                     "C:/x", "logs/db", "config.local.json", "core/.env", ".runtime/bin",
                     "examples/CON.txt", "core/NUL", "tools/./a", "core/x. ", "core/subjects/a"):
            with self.subTest(path=name), self.assertRaises(UpdateError):
                update_package._path(name)
        with self.assertRaises(UpdateError):
            update_boot.program(self.home, {"job": "../other"})
        self.build()
        with zipfile.ZipFile(self.archive, "a") as z:
            z.writestr("core/UPDATES.py", b"case collision")
        with self.assertRaisesRegex(UpdateError, "重名"):
            update_package.unpack(self.archive, self.home / "conflict", updates.VERSION, ROOT)

    def test_release(self):
        version = "999.1.2"
        target = "v" + version
        name = update_package.release_name(version)
        payload = b"release test"
        digest = hashlib.sha256(payload).hexdigest()
        url = "https://github.com/" + updates.REPO + "/releases/download/" + target + "/" + name
        asset = dict(name=name, size=len(payload), digest="sha256:" + digest,
                     state="uploaded", browser_download_url=url)
        meta = dict(tag_name=target, assets=[asset])
        self.assertEqual(update_download.asset(meta, target), (url, len(payload), digest))
        for change in ({"prerelease": True}, {"draft": True}, {"tag_name": "v" + updates.VERSION},
                       {"assets": []}, {"assets": [asset, asset]},
                       {"assets": [dict(asset, browser_download_url="https://example.org/other")]},
                       {"assets": [dict(asset, digest="")]}, {"assets": [dict(asset, size=0)]}):
            with self.assertRaises(UpdateError):
                update_download.asset({**meta, **change}, target)
        with patch.object(updates, "_get", return_value=meta), patch.object(update_download, "build_opener") as op:
            op.return_value.open.return_value = io.BytesIO(payload)
            update_download.download(target, self.archive, lambda done, total: None)
            self.assertEqual(self.archive.read_bytes(), payload)
            op.return_value.open.return_value = io.BytesIO(payload.upper())
            with self.assertRaisesRegex(UpdateError, "校验"):
                update_download.download(target, self.home / "bad", lambda *a: None)
        for url in ("https://example.org/app", "http://github.com/app", "https://github.com@evil.invalid"):
            with self.assertRaises(UpdateError):
                update_download._ReleaseRedirect().redirect_request(None, None, 302, "", {}, url)

    def test_power_loss(self):
        registry = self.data / "logs" / "subjects.json"
        registry.parent.mkdir()
        registry.write_bytes(b'{"current":"default"}')
        settings = self.data / "config.local.json"
        settings.write_bytes(b'{"example":true}')
        dbs = [self.data / p for p in ("index/study.db", "index/timetable.sqlite3",
               "subjects/生理学/index/study.db", "logs/mobile-revisions.sqlite3",
               "subjects/数学/logs/runtime/stage_cache.sqlite")]
        for path in dbs:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("CREATE TABLE original(id int)")
                c.execute("INSERT INTO original VALUES(1)")
        trial = dict(job=self.job, data=update_storage.data_mark(self.data),
                     version="9.0.1", commit=self.commit)
        with closing(sqlite3.connect(dbs[0])) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("INSERT INTO original VALUES(2)")
            c.commit()
            self.assertEqual(update_storage.snapshot(self.data, self.job), 6)
        self.assertFalse((self.data / ".study-updates" / self.job / settings.name).exists())
        update_storage.atomic_json(self.folder / "trial.json", trial)
        registry.write_bytes(b"{}")
        for path in dbs:
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("DROP TABLE original")
        with self.assertRaises(UpdateError):
            update_boot._recover(self.folder, self.home / "other")
        update_boot._recover(self.folder, self.data)
        self.assertEqual(update_storage.read_json(self.folder / "last.json")["phase"], "rolled_back")
        self.assertEqual(update_storage.read_json(registry)["current"], "default")
        self.assertTrue(update_storage.read_json(settings)["example"])
        for path in dbs:
            with closing(sqlite3.connect(path)) as c:
                values = c.execute("SELECT id FROM original ORDER BY id").fetchall()
                self.assertEqual(values, [(1,), (2,)] if path == dbs[0] else [(1,)])
        # Power loss after a successful commit must never roll back newer writes.
        update_storage.atomic_json(self.folder / "trial.json", trial)
        update_storage.atomic_json(self.folder / "current.json", trial)
        with closing(sqlite3.connect(dbs[0])) as c, c:
            c.execute("INSERT INTO original VALUES(3)")
        update_boot._recover(self.folder, self.data)
        self.assertEqual(update_storage.read_json(self.folder / "last.json")["phase"], "done")
        self.assertFalse((self.folder / "trial.json").exists())
        with closing(sqlite3.connect(dbs[0])) as c:
            self.assertEqual(c.execute("SELECT max(id) FROM original").fetchone()[0], 3)

    def test_gate(self):
        server = SimpleNamespace(server_address=("127.0.0.1", 1037))
        env = dict(STUDY_AGENT_INSTALL_ROOT=str(self.home), STUDY_AGENT_INSTANCE=uuid4().hex,
                   STUDY_AGENT_TRIAL="")
        with patch.dict(os.environ, env):
            self.assertFalse(app_upgrade.Installer(server, self.data, lambda: False, demo=True).available)
            manager = app_upgrade.Installer(server, self.data, lambda: True)
            self.assertTrue(manager.available)
            with self.assertRaisesRegex(UpdateError, "任务"):
                manager._seal()
            with self.assertRaisesRegex(UpdateError, "确认"):
                manager.start({})
            manager.busy = lambda: False
            self.assertTrue(manager.begin_request())
            manager.end_request()
            manager._seal()
            self.assertFalse(manager.begin_request())
        with patch.dict(os.environ, {**env, "STUDY_AGENT_TRIAL": self.job}):
            manager = app_upgrade.Installer(server, self.data, lambda: False)
            self.assertEqual(manager.status()["phase"], "validating")
            self.assertFalse(manager.begin_request())
            update_storage.atomic_json(self.folder / "current.json", {"job": self.job})
            self.assertTrue(manager.begin_request())
            manager.end_request()
            self.assertEqual(manager.status()["phase"], "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
