#!/usr/bin/env python3
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import yenile

import _test_destek

_test_destek.surum_kapisi()


BUL = Path(__file__).with_name("bul")
REFRESH = Path(__file__).with_name("yenile.py")


class ExocortexRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)
        self.home = self.base / "home"
        self.icloud_root = (
            self.home
            / "Library"
            / "Mobile Documents"
            / "com~apple~CloudDocs"
        )
        self.apps_root = self.base / "Applications"
        self.index = self.home / "Exocortex" / "00-INDEKS" / "dosya_indeksi.tsv"
        self.cache = (
            self.home
            / "Library"
            / "Caches"
            / "Exocortex"
            / "dosya_indeksi.sqlite3"
        )
        self.marker = self.index.parent / ".yenile-suruyor"
        self.lock = self.cache.parent / ".yenile.lock"
        self.index.parent.mkdir(parents=True)
        self.icloud_root.mkdir(parents=True)
        self.apps_root.mkdir(parents=True)
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["LC_ALL"] = "C"
        self._create_sample_files()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_sample_files(self):
        mac_file = self.home / "Desktop" / "Unique folder" / "line\tbreak\nname.md"
        mac_file.parent.mkdir(parents=True)
        mac_file.write_bytes(b"private file content must not enter TSV")

        cloud_file = self.icloud_root / "01-durum" / "cloud.md"
        cloud_file.parent.mkdir(parents=True)
        cloud_file.write_bytes(b"cloud metadata only")

        app_file = self.apps_root / "Sample.app" / "Contents" / "Info.plist"
        app_file.parent.mkdir(parents=True)
        app_file.write_bytes(b"application metadata only")

    def run_refresh(self):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(REFRESH),
                "--home",
                str(self.home),
                "--icloud-root",
                str(self.icloud_root),
                "--apps-root",
                str(self.apps_root),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_refresh_builds_path_only_index_and_v5_cache(self):
        result = self.run_refresh()

        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.index.read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            lines[0], "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1"
        )
        self.assertEqual(len(lines), 4)
        self.assertIn(
            "MAC\t39\t./Desktop/Unique folder/line\\tbreak\\nname.md",
            lines,
        )
        self.assertIn("ICLOUD\t19\t./01-durum/cloud.md", lines)
        self.assertIn("APPS\t25\t./Sample.app/Contents/Info.plist", lines)
        self.assertNotIn("private file content must not enter TSV", "\n".join(lines))
        self.assertFalse(self.marker.exists())

        connection = sqlite3.connect(
            self.cache.resolve().as_uri() + "?mode=ro", uri=True
        )
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            metadata = dict(connection.execute("SELECT key, value FROM metadata"))
        finally:
            connection.close()
        self.assertEqual(version, 5)
        self.assertEqual(metadata["index_path"], str(self.index.resolve()))
        self.assertEqual(int(metadata["row_count"]), len(lines) - 1)

        result = subprocess.run(
            ["zsh", str(BUL), "Unique folder"],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.home / "Desktop" / "Unique folder" / "line\\tbreak\\nname.md"), result.stdout)

    def test_refresh_excludes_live_index_and_cache_files(self):
        first = self.run_refresh()
        self.assertEqual(first.returncode, 0, first.stderr)

        second = self.run_refresh()
        self.assertEqual(second.returncode, 0, second.stderr)

        lines = self.index.read_text(encoding="utf-8").splitlines()
        indexed_paths = {
            line.split("\t", 2)[2]
            for line in lines[1:]
        }
        self.assertNotIn("./Exocortex/00-INDEKS/dosya_indeksi.tsv", indexed_paths)
        self.assertNotIn(
            "./Library/Caches/Exocortex/dosya_indeksi.sqlite3", indexed_paths
        )
        self.assertEqual(len(lines), 4)

    def test_refresh_excludes_library_and_own_index_dir(self):
        lib_file = self.home / "Library" / "Caches" / "iz.md"
        lib_file.parent.mkdir(parents=True)
        lib_file.write_bytes(b"library content must not enter TSV")
        own_file = self.index.parent / "not.md"
        own_file.write_text("own index dir must not enter TSV", encoding="utf-8")

        result = self.run_refresh()
        self.assertEqual(result.returncode, 0, result.stderr)

        body = "\n".join(self.index.read_text(encoding="utf-8").splitlines()[1:])
        self.assertNotIn("iz.md", body)
        self.assertNotIn("not.md", body)
        self.assertIn("Unique folder", body)

    def test_secure_outputs_locks_down_logs_and_dirs(self):
        logs = self.home / "Library" / "Logs" / "Exocortex"
        logs.mkdir(parents=True)
        log = logs / "deneme.log"
        log.write_text("x", encoding="utf-8")
        os.chmod(log, 0o644)
        index_dir = self.home / "Exocortex" / "00-INDEKS"
        index_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(index_dir, 0o755)

        yenile._secure_outputs(self.home)

        self.assertEqual(oct(log.stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(index_dir.stat().st_mode & 0o777), "0o700")

    def test_refresh_stamps_live_snapshot_line(self):
        snapshot = self.index.parent / "AGAC_HARITASI.md"
        snapshot.write_text(
            "# AĞAÇ HARİTASI — 27 Eylül 2026\n\n> Eski gövde.\n",
            encoding="utf-8",
        )
        result = self.run_refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = snapshot.read_text(encoding="utf-8")
        digest = hashlib.sha256(self.index.read_bytes()).hexdigest()
        self.assertIn(digest, body)
        self.assertIn("> CANLI KÜNYE (otomatik):", body)
        self.assertIn("MAC 1", body)
        self.assertIn("> Eski gövde.", body)
        second = self.run_refresh()
        self.assertEqual(second.returncode, 0, second.stderr)
        restamped = snapshot.read_text(encoding="utf-8")
        self.assertEqual(restamped.count("> CANLI KÜNYE"), 1)

    def test_stale_body_fingerprint_gets_warning_line(self):
        snapshot = self.index.parent / "AGAC_HARITASI.md"
        snapshot.write_text(
            "# AĞAÇ HARİTASI\n\n> CANLI KÜNYE (otomatik): eski\n"
            "> Gövde: `d77263f65049c84b299f848ed180946c85569dd36506ddc0de63d012c2955966`\n"
            "> SHA-256: `d77263f65049c84b299f848ed180946c85569dd36506ddc0de63d012c2955966`\n",
            encoding="utf-8",
        )
        result = self.run_refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = snapshot.read_text(encoding="utf-8")
        digest = hashlib.sha256(self.index.read_bytes()).hexdigest()
        self.assertIn(digest, body)
        self.assertIn("> UYARI (otomatik)", body)
        second = self.run_refresh()
        self.assertEqual(second.returncode, 0, second.stderr)
        restamped = snapshot.read_text(encoding="utf-8")
        self.assertEqual(restamped.count("> UYARI (otomatik)"), 1)
        self.assertEqual(restamped.count("> CANLI KÜNYE"), 1)

    def test_broken_snapshot_encoding_keeps_refresh_green(self):
        snapshot = self.index.parent / "AGAC_HARITASI.md"
        snapshot.write_bytes(b"# AGAC\n\n\xff\xfe bozuk kodlama \x00binary")
        result = self.run_refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.marker.exists())
        lines = self.index.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 4)

    def test_missing_source_keeps_the_last_good_index_and_cache(self):
        first = self.run_refresh()
        self.assertEqual(first.returncode, 0, first.stderr)
        old_index_hash = hashlib.sha256(self.index.read_bytes()).hexdigest()
        old_cache_hash = hashlib.sha256(self.cache.read_bytes()).hexdigest()

        shutil.rmtree(self.apps_root)
        failed = self.run_refresh()

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(
            hashlib.sha256(self.index.read_bytes()).hexdigest(), old_index_hash
        )
        self.assertEqual(
            hashlib.sha256(self.cache.read_bytes()).hexdigest(), old_cache_hash
        )
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
