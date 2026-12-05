#!/usr/bin/env python3
import os
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import bul_cache

import _test_destek

_test_destek.surum_kapisi()


BUL = Path(__file__).with_name("bul")
BUL_PATHS = Path(__file__).with_name("bul_paths.zsh")
CACHE_TOOL = Path(__file__).with_name("bul_cache.py")


class BulCacheCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.home = Path(self.temp_dir.name)
        self.index = self.home / "Exocortex" / "00-INDEKS" / "dosya_indeksi.tsv"
        self.index.parent.mkdir(parents=True)
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "ICLOUD\t1024\t./01-durum/DURUM.md\n"
            "APPS\t2048\t./My folder/durum.md\n"
            "ICLOUD\t512\t./notlar/ozet.txt\n",
            encoding="utf-8",
        )
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["LC_ALL"] = "C"
        self.cache = self.home / "Library" / "Caches" / "Exocortex" / "dosya_indeksi.sqlite3"
        self.icloud_root = self.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
        self.expected_durum_paths = [
            str(self.icloud_root / "01-durum" / "DURUM.md"),
            "/Applications/My folder/durum.md",
        ]

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_bul(self, *args):
        return subprocess.run(
            ["zsh", str(BUL), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def run_cache_tool(self, *args):
        return subprocess.run(
            ["python3", str(CACHE_TOOL), *map(str, args)],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def run_tam_yol(self, source, path, path_format="YOL", text=True):
        return subprocess.run(
            [
                "zsh",
                "-c",
                'source "$1"; tam_yol "$2" "$3" "$4"',
                "bul-path-test",
                str(BUL_PATHS),
                source,
                path,
                path_format,
            ],
            env=self.env,
            capture_output=True,
            text=text,
            check=False,
        )

    def test_explicit_build_enables_case_insensitive_search_in_index_order(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(self.cache.is_file(), "explicit build should create the local cache")

        result = self.run_bul("DURUM.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        paths = [line.partition("KB  ")[2] for line in result.stdout.splitlines()]
        self.assertEqual(paths, self.expected_durum_paths)

    def test_cache_build_omits_fts_content_and_docsize_tables(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        connection = sqlite3.connect(
            self.cache.resolve().as_uri() + "?mode=ro", uri=True
        )
        try:
            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            table_names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            name_fts_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name='name_fts'"
            ).fetchone()[0]
            directory_fts_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name='directory_fts'"
            ).fetchone()[0]
        finally:
            connection.close()

        self.assertEqual(user_version, 5)
        self.assertIn("detail=none", name_fts_sql.lower())
        self.assertIn("detail=none", directory_fts_sql.lower())
        self.assertNotIn("name_fts_content", table_names)
        self.assertNotIn("name_fts_docsize", table_names)
        self.assertNotIn("directory_fts_content", table_names)
        self.assertNotIn("directory_fts_docsize", table_names)

    def test_turkish_term_finds_ascii_path(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "ICLOUD\t1024\t./a/calisma-ahlaki/SKILL.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        result = self.run_bul("çalışma ahlakı")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("calisma-ahlaki/SKILL.md", result.stdout)

    def test_ascii_term_finds_turkish_path(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "ICLOUD\t1024\t./a/ÇALIŞMA-AHLAKI/SKILL.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        result = self.run_bul("calisma ahlaki")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ÇALIŞMA-AHLAKI/SKILL.md", result.stdout)

    def test_content_search_uses_icerik_index(self):
        desktop = self.home / "Desktop"
        desktop.mkdir()
        (desktop / "deneme.md").write_text(
            "aranan benzersiz kelime burada", encoding="utf-8"
        )
        icerik_db = self.home / "Library" / "Caches" / "Exocortex" / "icerik.sqlite3"
        self.icloud_root.mkdir(parents=True)
        icerik_tool = Path(__file__).with_name("icerik.py")
        built = subprocess.run(
            [
                "python3",
                str(icerik_tool),
                "build",
                str(icerik_db),
                "--home",
                str(self.home),
                "--icloud-root",
                str(self.icloud_root),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(built.returncode, 0, built.stderr)
        result = self.run_bul("-i", "benzersiz kelime")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deneme.md", result.stdout)
        self.assertIn("===", result.stdout)

    def test_content_search_falls_back_to_grep_without_index(self):
        desktop = self.home / "Desktop"
        desktop.mkdir()
        (desktop / "deneme.md").write_text(
            "aranan benzersiz kelime burada", encoding="utf-8"
        )
        result = self.run_bul("-i", "benzersiz kelime")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deneme.md", result.stdout)

    def test_grep_fallback_filters_private_name_variants(self):
        desktop = self.home / "Desktop"
        desktop.mkdir()
        (desktop / "ÇEKİRDEK.md").write_text(
            "aranan benzersiz kelime burada", encoding="utf-8"
        )
        (desktop / "acik.md").write_text(
            "aranan benzersiz kelime burada", encoding="utf-8"
        )
        result = self.run_bul("-i", "benzersiz kelime")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("acik.md", result.stdout)
        self.assertNotIn("EKİRDEK", result.stdout)

    def test_grep_fallback_searches_every_colon_separated_dir(self):
        birinci = self.home / "yedek-bir"
        ikinci = self.home / "yedek-iki"
        disarida = self.home / "yedek-disi"
        for dizin in (birinci, ikinci, disarida):
            dizin.mkdir()
        sozluk = "ikili yedek kelimesi burada"
        (birinci / "birinci.md").write_text(sozluk, encoding="utf-8")
        (ikinci / "ikinci.md").write_text(sozluk, encoding="utf-8")
        (disarida / "disarida.md").write_text(sozluk, encoding="utf-8")

        self.env["EXOCORTEX_FALLBACK_DIRS"] = f"{birinci}:{ikinci}"
        result = self.run_bul("-i", "ikili yedek kelimesi")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(birinci / "birinci.md"), result.stdout)
        self.assertIn(str(ikinci / "ikinci.md"), result.stdout)
        self.assertNotIn("disarida.md", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_exocortex_python_degiskeni_bul_icinde_kullanilir(self):
        """EXOCORTEX_PYTHON verilince 'bul' kabuğu o yorumlayıcıyı çağırmalı.

        Özellik 2026-12-05'te eklendi ama test edilmemişti; env yalnız
        belgelenmiş, kodda bağlanmamış olabilirdi. Sahte yorumlayıcı kendini
        bir işaret dosyasına yazar, sonra gerçek python3'e devreder.
        """
        marker = self.home / "python-cagrildi.txt"
        sahte = self.home / "sahte-python"
        sahte.write_text(
            "#!/bin/sh\n"
            f'echo cagrildi >> "{marker}"\n'
            'exec python3 "$@"\n',
            encoding="utf-8",
        )
        sahte.chmod(0o755)
        self.env["EXOCORTEX_PYTHON"] = str(sahte)

        result = self.run_bul("-i", "durum")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            marker.exists(),
            "EXOCORTEX_PYTHON kullanilmadi; stderr: " + result.stderr,
        )
        self.assertGreater(marker.read_text(encoding="utf-8").count("cagrildi"), 0)

    def test_exocortex_python_verilmezse_path_teki_python3_kullanilir(self):
        """Karşı test: env yoksa sahte yorumlayıcı hiç çalışmamalı."""
        marker = self.home / "python-cagrildi.txt"
        sahte = self.home / "sahte-python"
        sahte.write_text(
            "#!/bin/sh\n"
            f'echo cagrildi >> "{marker}"\n'
            'exec python3 "$@"\n',
            encoding="utf-8",
        )
        sahte.chmod(0o755)
        self.env.pop("EXOCORTEX_PYTHON", None)

        result = self.run_bul("-i", "durum")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists(), "env yokken sahte yorumlayici calisti")

    def test_escape_path_command_preserves_unicode_and_encodes_controls(self):
        path = "./notlar/çalışma\\klasörü\tsekme\nyeni\rkontrol\x01\x7f.md"

        result = self.run_cache_tool("escape-path", path)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "./notlar/çalışma\\\\klasörü\\tsekme\\nyeni\\rkontrol\\x01\\x7f.md",
        )

    def test_staged_cache_remains_valid_after_index_publish(self):
        staged_index = self.index.with_name("dosya_indeksi.tsv.next")
        staged_index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./Published/report.md\n",
            encoding="utf-8",
        )
        staged_cache = self.cache.parent / "dosya_indeksi.sqlite3.next"

        built = self.run_cache_tool(
            "build", staged_index, staged_cache, self.index
        )
        self.assertEqual(built.returncode, 0, built.stderr)
        os.replace(staged_index, self.index)

        result = self.run_cache_tool(
            "search", self.index, staged_cache, "Published", "60"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "MAC\t128\t./Published/report.md\tYOL_ESCAPED_V1\n",
        )

    def test_escape_path_command_encodes_bare_newline_name(self):
        path = "./notlar/satır\nsonu.md"

        result = self.run_cache_tool("escape-path", path)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "./notlar/satır\\nsonu.md")

    def test_v2_cache_remains_searchable_after_directory_fts_v4_upgrade(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        connection = sqlite3.connect(self.cache)
        try:
            names = connection.execute(
                "SELECT id, basename FROM entries ORDER BY id"
            ).fetchall()
            connection.execute("DROP TABLE name_fts")
            connection.execute("DROP TABLE directory_fts")
            connection.execute(
                "CREATE VIRTUAL TABLE name_fts USING "
                "fts5(basename, tokenize='trigram', content='', columnsize=0)"
            )
            connection.executemany(
                "INSERT INTO name_fts(rowid, basename) VALUES (?, ?)", names
            )
            connection.execute(
                "UPDATE metadata SET value='2' WHERE key='schema_version'"
            )
            connection.execute("PRAGMA user_version=2")
            connection.commit()
        finally:
            connection.close()

        result = self.run_bul("DURUM.md")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            self.expected_durum_paths,
        )

    def test_detail_none_trigram_candidates_are_exactly_filtered(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./abcde.md\n"
            "MAC\t128\t./abcXbcdXcde.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("abcde")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "abcde.md")],
        )

    def test_detail_none_search_handles_quotes_in_terms(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            'MAC\t128\t./notes/a"bc.md\n',
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul('a"bc')

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "notes" / 'a"bc.md')],
        )

    def test_cached_search_finds_a_directory_name(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./UniqueFolder/report.pdf\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("UniqueFolder")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "UniqueFolder" / "report.pdf")],
        )

    def test_uncached_search_finds_a_directory_name(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./UniqueFolder/report.pdf\n",
            encoding="utf-8",
        )

        result = self.run_bul("UniqueFolder")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "UniqueFolder" / "report.pdf")],
        )

    def test_cached_search_shares_the_result_limit_across_sources(self):
        rows = ["KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1"]
        rows.extend(
            f"MAC\t128\t./mac/needle-{number:03d}.md" for number in range(65)
        )
        rows.extend(
            (
                "ICLOUD\t128\t./icloud/needle-cloud.md",
                "APPS\t128\t./apps/needle-app.md",
            )
        )
        self.index.write_text("\n".join(rows) + "\n", encoding="utf-8")
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("needle")

        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 60)
        self.assertEqual([line.split()[0] for line in lines[:3]], ["MAC", "ICLOUD", "APPS"])

    def test_uncached_search_shares_the_result_limit_across_sources(self):
        rows = ["KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1"]
        rows.extend(
            f"MAC\t128\t./mac/needle-{number:03d}.md" for number in range(65)
        )
        rows.extend(
            (
                "ICLOUD\t128\t./icloud/needle-cloud.md",
                "APPS\t128\t./apps/needle-app.md",
            )
        )
        self.index.write_text("\n".join(rows) + "\n", encoding="utf-8")

        result = self.run_bul("needle")

        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 60)
        self.assertEqual([line.split()[0] for line in lines[:3]], ["MAC", "ICLOUD", "APPS"])

    def test_search_uses_tsv_while_refresh_marker_exists(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        with self.index.open("a", encoding="utf-8") as index_file:
            index_file.write("ICLOUD\t128\t./fresh-folder/fresh.md\n")
        marker = self.index.parent / ".yenile-suruyor"
        marker.touch()

        result = self.run_bul("fresh-folder")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.icloud_root / "fresh-folder" / "fresh.md")],
        )

    def test_cache_build_rejects_the_index_as_its_own_cache(self):
        original_index = self.index.read_bytes()

        result = self.run_cache_tool("build", self.index, self.index)

        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.index.read_bytes(), original_index)

    def test_cache_build_rejects_a_cache_symlink_to_the_index(self):
        cache_alias = self.home / "index-cache-alias.sqlite3"
        cache_alias.symlink_to(self.index)
        original_index = self.index.read_bytes()

        result = self.run_cache_tool("build", self.index, cache_alias)

        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.index.read_bytes(), original_index)
        self.assertTrue(cache_alias.is_symlink())

    def test_cache_build_stores_shared_directory_prefix_once(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t100\t./shared/dir/a.md\n"
            "APPS\t200\t./shared/dir/b.md\n"
            "ICLOUD\t50\t./other/c.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        connection = sqlite3.connect(
            self.cache.resolve().as_uri() + "?mode=ro", uri=True
        )
        try:
            entry_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(entries)")
            }
            entries = connection.execute(
                "SELECT directory_id, basename FROM entries ORDER BY id"
            ).fetchall()
            directory_indexes = connection.execute(
                "PRAGMA index_list('directories')"
            ).fetchall()
            directory_fts_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='directory_fts'"
            ).fetchone() is not None
            shared_directory_fts_rows = (
                connection.execute(
                    "SELECT rowid FROM directory_fts "
                    "WHERE directory_fts MATCH ? ORDER BY rowid",
                    ('"sha" AND "har"',),
                ).fetchall()
                if directory_fts_exists
                else []
            )
            other_directory_fts_rows = (
                connection.execute(
                    "SELECT rowid FROM directory_fts "
                    "WHERE directory_fts MATCH ? ORDER BY rowid",
                    ('"oth" AND "the"',),
                ).fetchall()
                if directory_fts_exists
                else []
            )
        finally:
            connection.close()

        self.assertNotIn("path", entry_columns)
        self.assertIn("directory_id", entry_columns)
        self.assertIn("basename", entry_columns)
        self.assertEqual(entries[0][0], entries[1][0])
        self.assertNotEqual(entries[0][0], entries[2][0])
        self.assertEqual(directory_indexes, [])
        self.assertTrue(directory_fts_exists)
        self.assertEqual(shared_directory_fts_rows, [(1,)])
        self.assertEqual(other_directory_fts_rows, [(2,)])

    def test_cache_reconstructs_full_paths_from_shared_directories(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t100\t./shared/dir/a.md\n"
            "APPS\t200\t./shared/dir/b.md\n"
            "ICLOUD\t50\t./other/c.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("-t", "md")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("MB  ")[2] for line in result.stdout.splitlines()],
            [
                "/Applications/shared/dir/b.md",
                str(self.home / "shared" / "dir" / "a.md"),
                str(self.icloud_root / "other" / "c.md"),
            ],
        )

    def test_search_without_cache_uses_tsv_and_does_not_create_cache(self):
        result = self.run_bul("DURUM.md")

        self.assertEqual(result.returncode, 0, result.stderr)
        paths = [line.partition("KB  ")[2] for line in result.stdout.splitlines()]
        self.assertEqual(paths, self.expected_durum_paths)
        self.assertFalse(self.cache.exists())

    def test_largest_files_mode_displays_resolved_paths_in_size_order(self):
        result = self.run_bul("-b", "20")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("MB  ")[2] for line in result.stdout.splitlines()],
            [
                "/Applications/My folder/durum.md",
                str(self.icloud_root / "01-durum" / "DURUM.md"),
                str(self.icloud_root / "notlar" / "ozet.txt"),
            ],
        )

    def test_cached_listing_modes_keep_size_order_and_full_paths(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        largest = self.run_bul("-b", "20")
        extensions = self.run_bul("-t", "md")

        self.assertEqual(largest.returncode, 0, largest.stderr)
        self.assertEqual(extensions.returncode, 0, extensions.stderr)
        self.assertEqual(
            [line.partition("MB  ")[2] for line in largest.stdout.splitlines()],
            [
                "/Applications/My folder/durum.md",
                str(self.icloud_root / "01-durum" / "DURUM.md"),
                str(self.icloud_root / "notlar" / "ozet.txt"),
            ],
        )
        self.assertEqual(
            [line.partition("MB  ")[2] for line in extensions.stdout.splitlines()],
            [
                "/Applications/My folder/durum.md",
                str(self.icloud_root / "01-durum" / "DURUM.md"),
            ],
        )

    def test_cached_listing_modes_match_legacy_tie_order(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./z.md\n"
            "MAC\t128\t./a.md\n"
            "MAC\t128\t./m.md\n",
            encoding="utf-8",
        )
        legacy_largest = self.run_bul("-b", "20")
        legacy_extensions = self.run_bul("-t", "md")
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        cached_largest = self.run_bul("-b", "20")
        cached_extensions = self.run_bul("-t", "md")

        self.assertEqual(legacy_largest.returncode, 0, legacy_largest.stderr)
        self.assertEqual(legacy_extensions.returncode, 0, legacy_extensions.stderr)
        self.assertEqual(cached_largest.returncode, 0, cached_largest.stderr)
        self.assertEqual(cached_extensions.returncode, 0, cached_extensions.stderr)
        self.assertEqual(cached_largest.stdout, legacy_largest.stdout)
        self.assertEqual(cached_extensions.stdout, legacy_extensions.stdout)

    def test_cached_listing_modes_match_legacy_mixed_source_ties(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "ICLOUD\t128\t./a.md\n"
            "APPS\t128\t./b.md\n"
            "MAC\t128\t./c.md\n"
            "MAC\t256\t./d.md\n",
            encoding="utf-8",
        )
        legacy_largest = self.run_bul("-b", "20")
        legacy_extensions = self.run_bul("-t", "md")
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        cached_largest = self.run_bul("-b", "20")
        cached_extensions = self.run_bul("-t", "md")

        self.assertEqual(legacy_largest.returncode, 0, legacy_largest.stderr)
        self.assertEqual(legacy_extensions.returncode, 0, legacy_extensions.stderr)
        self.assertEqual(cached_largest.returncode, 0, cached_largest.stderr)
        self.assertEqual(cached_extensions.returncode, 0, cached_extensions.stderr)
        self.assertEqual(cached_largest.stdout, legacy_largest.stdout)
        self.assertEqual(cached_extensions.stdout, legacy_extensions.stdout)

    def test_unsupported_cache_version_closes_connection(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        connection = sqlite3.connect(self.cache)
        try:
            connection.execute("PRAGMA user_version = 4")
            connection.commit()
        finally:
            connection.close()
        opened = []
        real_connect = sqlite3.connect

        def tracking(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            opened.append(conn)
            return conn

        with mock.patch.object(
            bul_cache.sqlite3, "connect", side_effect=tracking
        ):
            with self.assertRaisesRegex(bul_cache.CacheError, "sürümü"):
                bul_cache._open_verified(self.index, self.cache)
        self.assertTrue(opened)
        for conn in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")

    def test_extension_mode_displays_resolved_paths_in_size_order(self):
        result = self.run_bul("-t", "md")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("MB  ")[2] for line in result.stdout.splitlines()],
            [
                "/Applications/My folder/durum.md",
                str(self.icloud_root / "01-durum" / "DURUM.md"),
            ],
        )

    def test_largest_files_mode_fails_without_partial_output_on_unknown_source(self):
        with self.index.open("a", encoding="utf-8") as index_file:
            index_file.write("OTHER\t1\t./unknown.md\n")

        result = self.run_bul("-b", "20")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_cached_listing_modes_reject_a_stale_index(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        with self.index.open("a", encoding="utf-8") as index_file:
            index_file.write("MAC\t4096\t./new-entry.md\n")

        for arguments in (("-b", "20"), ("-t", "md")):
            with self.subTest(mode=arguments[0]):
                result = self.run_bul(*arguments)

                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("Önbellek eski", result.stderr)

    def test_search_displays_control_characters_as_visible_escapes(self):
        with self.index.open("a", encoding="utf-8") as index_file:
            index_file.write("MAC\t128\t./notes/line\\nname.md\n")
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("line")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "notes") + "/line\\nname.md"],
        )

    def test_unknown_source_fails_without_partial_search_output(self):
        with self.index.open("a", encoding="utf-8") as index_file:
            index_file.write("OTHER\t4096\t./01-durum/DURUM.md\n")
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("DURUM.md")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_legacy_yol_format_resolves_without_cache(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL\n"
            "MAC\t128\t./notes/literal\\nname.md\n",
            encoding="utf-8",
        )

        result = self.run_bul("literal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "notes") + r"/literal\\nname.md"],
        )

    def test_legacy_yol_format_resolves_with_cache(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL\n"
            "MAC\t128\t./notes/literal\\nname.md\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("literal")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "notes") + r"/literal\\nname.md"],
        )

    def test_short_query_finds_folded_turkish_path(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./Belgeler/IŞIK/not.md\n",
            encoding="utf-8",
        )
        built = self.run_cache_tool("build", self.index, self.cache, self.index)
        self.assertEqual(built.returncode, 0, built.stderr)
        result = self.run_cache_tool("search", self.index, self.cache, "is", "60")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("IŞIK", result.stdout)

    def test_blank_folded_needle_returns_empty(self):
        built = self.run_cache_tool("build", self.index, self.cache, self.index)
        self.assertEqual(built.returncode, 0, built.stderr)
        result = self.run_cache_tool(
            "search", self.index, self.cache, "_", "60"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_one_character_search_uses_the_cache(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("m")
        self.assertEqual(result.returncode, 0, result.stderr)
        paths = [line.partition("KB  ")[2] for line in result.stdout.splitlines()]
        self.assertEqual(paths, self.expected_durum_paths)

    def test_one_character_search_finds_directory_name_without_fts_content(self):
        self.index.write_text(
            "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
            "MAC\t128\t./m-folder/report.pdf\n",
            encoding="utf-8",
        )
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)

        result = self.run_bul("m")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            [str(self.home / "m-folder" / "report.pdf")],
        )

    def test_search_rejects_changed_index_even_when_file_metadata_is_restored(self):
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        previous_stat = self.index.stat()

        changed = self.index.read_text(encoding="utf-8").replace(
            "DURUM.md", "ZURUM.md"
        )
        self.index.write_text(changed, encoding="utf-8")
        os.utime(
            self.index,
            ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns),
        )

        result = self.run_bul("DURUM.md")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("özeti değişti", result.stderr)

    def test_failed_rebuild_keeps_previous_cache_usable(self):
        original_index = self.index.read_bytes()
        built = self.run_bul("--cache-build")
        self.assertEqual(built.returncode, 0, built.stderr)
        original_cache_hash = hashlib.sha256(self.cache.read_bytes()).hexdigest()
        original_stat = self.index.stat()

        self.index.write_text("KAYNAK\tBOYUT_BAYT\tYOL\nBOZUK\tSATIR\n", encoding="utf-8")
        failed = self.run_bul("--cache-build")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(
            hashlib.sha256(self.cache.read_bytes()).hexdigest(),
            original_cache_hash,
        )
        self.assertEqual(list(self.cache.parent.glob("*.building")), [])

        self.index.write_bytes(original_index)
        os.utime(
            self.index,
            ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
        )
        result = self.run_bul("DURUM.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.partition("KB  ")[2] for line in result.stdout.splitlines()],
            self.expected_durum_paths,
        )

    def test_build_rejects_a_header_ending_in_bare_carriage_return(self):
        self.index.write_bytes(b"KAYNAK\tBOYUT_BAYT\tYOL\r")

        result = self.run_bul("--cache-build")

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.cache.exists())

    def test_mac_source_resolves_under_home(self):
        result = self.run_tam_yol("MAC", "./Desktop/rapor.md")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.home / "Desktop" / "rapor.md"))

    def test_icloud_source_resolves_under_clouddocs(self):
        result = self.run_tam_yol("ICLOUD", "./notlar/rapor.md")

        self.assertEqual(result.returncode, 0, result.stderr)
        root = self.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
        self.assertEqual(result.stdout.strip(), str(root / "notlar" / "rapor.md"))

    def test_apps_source_resolves_under_applications(self):
        result = self.run_tam_yol("APPS", "./Safari.app/Contents/Info.plist")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "/Applications/Safari.app/Contents/Info.plist",
        )

    def test_unknown_source_fails_instead_of_defaulting_to_home(self):
        result = self.run_tam_yol("OTHER", "./Desktop/rapor.md")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_path_resolution_rejects_absolute_and_parent_traversal_paths(self):
        for unsafe_path in ("/etc/passwd", "../secret", "./Desktop/../../secret"):
            with self.subTest(path=unsafe_path):
                result = self.run_tam_yol("MAC", unsafe_path)

                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_legacy_yol_keeps_literal_backslash_sequences(self):
        encoded_looking_path = r"./notlar/literal\nname.md"

        result = self.run_tam_yol("MAC", encoded_looking_path, "YOL")

        self.assertEqual(result.returncode, 0, result.stderr)
        expected = str(self.home / "notlar" / r"literal\nname.md")
        self.assertEqual(result.stdout, expected + "\n")

    def test_escaped_v1_decodes_control_bytes_and_preserves_utf8(self):
        encoded_path = r"./notlar/çalışma\\klasörü\tsekme\nyeni\rkontrol\x01\x7f.md"

        result = self.run_tam_yol(
            "MAC", encoded_path, "YOL_ESCAPED_V1", text=False
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        expected = (
            str(self.home / "notlar")
            + "/çalışma\\klasörü\tsekme\nyeni\rkontrol\x01\x7f.md\n"
        )
        self.assertEqual(result.stdout, expected.encode("utf-8"))

    def test_escaped_v1_rejects_malformed_and_nul_escapes(self):
        invalid_cases = (
            "./notlar/trailing\\",
            r"./notlar/unknown\q",
            r"./notlar/bad-hex\xG0",
            r"./notlar/nul\x00",
            r"./notlar/slash\x2fescape",
            "./notlar/raw\x01control",
        )
        for path in invalid_cases:
            with self.subTest(path=path):
                result = self.run_tam_yol("MAC", path, "YOL_ESCAPED_V1")

                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_unknown_path_format_is_rejected(self):
        result = self.run_tam_yol("MAC", "./notlar/rapor.md", "YOL_V2")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_missing_path_format_is_rejected(self):
        result = self.run_tam_yol("MAC", "./notlar/rapor.md", "")

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_failed_resolution_clears_previous_resolved_path(self):
        result = subprocess.run(
            [
                "zsh",
                "-c",
                'source "$1"; tam_yol "$2" "$3" >/dev/null; '
                'tam_yol "$2" "$4" "$5" >/dev/null 2>&1; result_code=$?; '
                '[[ $result_code -eq 2 && -z "$REPLY" ]]',
                "bul-path-test",
                str(BUL_PATHS),
                "MAC",
                "./first.md",
                r"./bad\q",
                "YOL_ESCAPED_V1",
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
