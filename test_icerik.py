#!/usr/bin/env python3
import fcntl
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock


sys.path.insert(0, str(Path(__file__).with_name("icerik.py").parent))
import icerik

import _test_destek

_test_destek.surum_kapisi()


class NormalizeTests(unittest.TestCase):
    def test_turkish_diacritics_and_case(self):
        self.assertEqual(icerik.normalize("Dış Beyin"), "dis beyin")
        self.assertEqual(icerik.normalize("ÖNEMLİ"), "onemli")
        self.assertEqual(icerik.normalize("çalışma ahlakı"), "calisma ahlaki")

    def test_underscore_and_hyphen_fold_to_space(self):
        self.assertEqual(icerik.normalize("dış_beyin"), "dis beyin")
        self.assertEqual(icerik.normalize("dis-beyin"), "dis beyin")

    def test_empty_text(self):
        self.assertEqual(icerik.normalize(""), "")


class PrivateCutTests(unittest.TestCase):
    def test_cut_at_ozel_marker(self):
        self.assertEqual(
            icerik._cut_private("başlık\n[özel]\ngizli"), "başlık\n"
        )

    def test_cut_case_insensitive(self):
        self.assertEqual(icerik._cut_private("metin\n[ÖZEL]\ngizli"), "metin\n")

    def test_no_marker_keeps_text(self):
        text = "tamamen açık metin"
        self.assertEqual(icerik._cut_private(text), text)


class ContentIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.icloud = self.base / "icloud"
        self.home.mkdir()
        self.icloud.mkdir()
        self.db = self.base / "icerik.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def _write(self, rel, content):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _build(self):
        return icerik.build(self.db, self.home, self.icloud, None)

    def _update(self):
        return icerik.update(self.db, self.home, self.icloud)

    def test_build_and_search_finds_document(self):
        self._write(
            "notlar/dis_beyin.md",
            "# Dış Beyin\n\nDış beyin yerelde arayan bir sistemdir.\n",
        )
        self._build()

        results = icerik.search(self.db, "dış beyin", 5)
        self.assertEqual(len(results), 1)
        source, path, ext, page, snippet = results[0]
        self.assertIn("dis_beyin.md", path)
        self.assertIn("Dış beyin", snippet)

    def test_private_section_not_in_snippet(self):
        self._write(
            "notlar/sevgi.md",
            "Sevgi, insanı tamamlayan en önemli değerdir.\n[özel]\ngizli kısım\n",
        )
        self._build()

        results = icerik.search(self.db, "sevgi", 5)
        self.assertEqual(len(results), 1)
        snippet = results[0][4]
        self.assertIn("Sevgi", snippet)
        self.assertNotIn("gizli", snippet)

    def test_skip_git_and_node_modules(self):
        self._write("notlar/ok.md", "aranan kelime burada açıkça geçmektedir")
        self._write(".git/gizli.md", "aranan kelime git")
        self._write("node_modules/x.md", "aranan kelime node")
        self._build()

        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 1)
        self.assertIn("ok.md", paths[0])

    def test_question_words_are_dropped(self):
        self._write("a/sevgi.md", "sevgi en yüce duygudur")
        self._build()
        results = icerik.search(self.db, "sevgi hangi dosyada", 10)
        self.assertEqual(len(results), 1)
        self.assertIn("sevgi.md", results[0][1])

    def test_degradation_drops_absent_tokens(self):
        self._write("a/sevgi.md", "sevgi en yüce duygudur")
        self._build()
        results = icerik.search(self.db, "sevgi zeytin", 10)
        self.assertEqual(len(results), 1)
        self.assertIn("sevgi.md", results[0][1])

    def test_fold_matches_ascii_and_turkish(self):
        self._write("a/calisma-ahlaki.md", "çalışma ahlakı kuralları burada")
        self._build()
        results = icerik.search(self.db, "calisma ahlaki", 10)
        self.assertEqual(len(results), 1)
        self.assertIn("calisma-ahlaki.md", results[0][1])

    def test_subset_phrase_ranks_above_scattered(self):
        self._write("a/gercek.md", "çalışma ahlakı kuralları burada")
        self._write("b/transkript.md", "çalışma ile ahlakı kurallarım dosyada geçiyor")
        self._build()
        results = icerik.search(self.db, "çalışma ahlakı kurallarım dosyada", 10)
        self.assertEqual(len(results), 2)
        self.assertIn("gercek.md", results[0][1])
        self.assertIn("transkript.md", results[1][1])

    def test_update_missing_index_self_heals_to_build(self):
        self._write("notlar/ok.md", "aranan kelime burada açıkça geçmektedir")
        db = self.base / "yok.sqlite3"
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(icerik.__file__).resolve()),
                "update",
                str(db),
                "--home",
                str(self.home),
                "--icloud-root",
                str(self.icloud),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("tam indeks kuruluyor", proc.stderr)
        self.assertTrue(db.exists())
        results = icerik.search(db, "aranan kelime", 5)
        self.assertEqual(len(results), 1)
        self.assertIn("ok.md", results[0][1])

    def test_snippet_from_deep_in_long_document(self):
        filler = "\n".join(f"doldurma satiri {i}" for i in range(80))
        self._write("a/uzun.md", filler + "\naranan kelime sonlarda burada")
        self._build()
        results = icerik.search(self.db, "aranan kelime", 5)
        self.assertEqual(len(results), 1)
        self.assertIn("sonlarda burada", results[0][4])

    def test_canonical_config_ranks_above_worktree_copy(self):
        self._write(
            ".config/opencode/skill/calisma-ahlaki/SKILL.md",
            "çalışma ahlakı kuralları burada",
        )
        self._write(
            "leibniz2/worktree/skills/calisma-ahlaki/SKILL.md",
            "çalışma ahlakı kuralları burada",
        )
        self._build()
        results = icerik.search(self.db, "çalışma ahlakı", 10)
        self.assertEqual(len(results), 1)
        self.assertIn(".config/opencode", results[0][1])

    def test_cekirdek_copies_are_excluded(self):
        self._write("ok.md", "aranan kelime normal dosya")
        self._write("CEKIRDEK.md", "aranan kelime gizli çekirdek")
        self._write("kopya/02_CEKIRDEK.md.md", "aranan kelime gizli kopya")
        self._build()
        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 1)
        self.assertIn("ok.md", paths[0])

    def test_skip_macosx_and_miniforge(self):
        self._write("notlar/ok.md", "aranan kelime burada açıkça geçmektedir")
        self._write("__MACOSX/._gizli.md", "aranan kelime macosx")
        self._write("pinokio/bin/miniforge/pkgs/x.md", "aranan kelime conda")
        self._build()

        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 1)
        self.assertIn("ok.md", paths[0])

    def test_phrase_match_ranks_before_scattered(self):
        self._write("a/tam_obek.md", "dış beyin kavramı çok önemlidir")
        self._write("b/daginik.md", "dış dünya gürültülüdür ve beyin yorulur")
        self._build()

        results = icerik.search(self.db, "dış beyin", 10)
        self.assertEqual(len(results), 2)
        self.assertIn("tam_obek.md", results[0][1])

    def test_title_match_ranks_above_body_match(self):
        self._write("a/baslik.md", "# Dış beyin\n\nBu belge dış beyin kavramını anlatır.\n")
        filler = "doldurucu metin " * 40
        self._write("b/govde.md", filler + " dış beyin kavramı burada geçiyor.\n")
        self._build()

        results = icerik.search(self.db, "dış beyin", 10)
        self.assertIn("baslik.md", results[0][1])

    def test_no_match_returns_empty(self):
        self._write("a/ok.md", "tamamen ilgisiz ve alakasız bir metin parçası")
        self._build()
        self.assertEqual(icerik.search(self.db, "bulunmayan terim", 5), [])

    def test_unreadable_dir_is_reported(self):
        self._write("ok/ok.md", "aranan kelime burada açıkça geçmektedir")
        hidden = self.home / "gizli_klasor"
        hidden.mkdir()
        os.chmod(hidden, 0o000)
        try:
            stats = self._build()
        finally:
            os.chmod(hidden, 0o700)
        self.assertGreater(len(stats["skipped_dirs"]), 0)

    def test_update_adds_new_file(self):
        self._write("notlar/eskidir.md", "aranan kelime eskide")
        self._build()
        self._write("notlar/yeni.md", "aranan kelime yeni dosyada")
        stats = self._update()
        self.assertEqual(stats["added"], 1)
        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertTrue(any("yeni.md" in p for p in paths))

    def test_update_detects_modified_file(self):
        path = self._write("notlar/degisen.md", "aranan kelime ilk hali")
        self._build()
        path.write_text("aranan kelime ikinci hali tamamen farklıdır", encoding="utf-8")
        stats = self._update()
        self.assertEqual(stats["changed"], 1)
        results = icerik.search(self.db, "aranan kelime", 10)
        snippet = results[0][4]
        self.assertIn("ikinci", snippet)

    def test_update_removes_deleted_file(self):
        path = self._write("notlar/silinen.md", "aranan kelime silinecek")
        self._build()
        path.unlink()
        stats = self._update()
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(icerik.search(self.db, "aranan kelime", 10), [])

    def test_update_no_changes_is_fast_path(self):
        self._write("notlar/duruyor.md", "aranan kelime duruyor")
        self._build()
        stats = self._update()
        self.assertEqual(stats["added"], 0)
        self.assertEqual(stats["changed"], 0)
        self.assertEqual(stats["removed"], 0)

    def test_prefix_match_finds_suffixed_form(self):
        self._write("a/kurallar.md", "burada kurallar sıralanmıştır")
        self._build()
        results = icerik.search(self.db, "kural", 10)
        self.assertEqual(len(results), 1)
        self.assertIn("kurallar.md", results[0][1])

    def test_query_punctuation_is_cleaned(self):
        self._write("a/kural.md", "burada bir kural vardır")
        self._build()
        results = icerik.search(self.db, "kural?", 10)
        self.assertEqual(len(results), 1)
        self.assertIn("kural.md", results[0][1])

    def test_dedup_collapses_identical_content(self):
        self._write("a/kopya1.md", "aranan kelime aynı içerik iki yerde")
        self._write("b/kopya2.md", "aranan kelime aynı içerik iki yerde")
        self._build()
        deduped = icerik.search(self.db, "aranan kelime", 10)
        self.assertEqual(len(deduped), 1)
        all_results = icerik.search(self.db, "aranan kelime", 10, dedup=False)
        self.assertEqual(len(all_results), 2)


    def test_skip_venv_like_dirs_and_site_packages(self):
        self._write("notlar/ok.md", "aranan kelime burada açıkça geçmektedir")
        self._write(".venv_z3/pyvenv.cfg", "home = /usr/bin")
        self._write(".venv_z3/lib/x.md", "aranan kelime venv")
        self._write("proje/site-packages/y.md", "aranan kelime paket")
        self._write("proje/kod/z.md", "aranan kelime normal kod")
        self._build()

        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 2)
        self.assertTrue(any("ok.md" in p for p in paths))
        self.assertTrue(any("z.md" in p for p in paths))

    def test_update_purges_newly_excluded_dir(self):
        self._write("eski/kutuphane/x.md", "aranan kelime eski kapsam")
        self._build()
        self.assertEqual(len(icerik.search(self.db, "aranan kelime", 10)), 1)
        old = icerik.SKIP_DIRS
        icerik.SKIP_DIRS = old | {"eski"}
        try:
            stats = self._update()
        finally:
            icerik.SKIP_DIRS = old
        self.assertEqual(stats["removed"], 1)
        self.assertTrue(any("x.md" in p for p in stats["removed_sample"]))
        self.assertEqual(icerik.search(self.db, "aranan kelime", 10), [])

    def test_update_empty_root_skips_removals(self):
        ipath = self.icloud / "bulut.md"
        ipath.write_text("aranan kelime bulutta duruyor", encoding="utf-8")
        self._build()
        os.chmod(self.icloud, 0o000)
        try:
            stats = self._update()
        finally:
            os.chmod(self.icloud, 0o700)
        self.assertEqual(stats["removed"], 0)
        self.assertIn("ICLOUD", stats["guarded_sources"])
        self.assertEqual(len(icerik.search(self.db, "aranan kelime", 10)), 1)

    def test_update_reports_removed_sample(self):
        path = self._write("notlar/silinen.md", "aranan kelime silinecek")
        self._build()
        path.unlink()
        stats = self._update()
        self.assertEqual(stats["removed"], 1)
        self.assertTrue(any("silinen.md" in p for p in stats["removed_sample"]))

    def test_cut_private_with_turkish_capital_i(self):
        text = "İ " * 25 + "açık kısım\n[ÖZEL]\nçok gizli sır"
        cut = icerik._cut_private(text)
        self.assertIn("açık", cut)
        self.assertNotIn("ÖZEL", cut)
        self.assertNotIn("gizli", cut)

    def test_cut_private_marker_variants(self):
        variants = [
            "[özel]",
            "[ÖZEL]",
            "[ozel]",
            "[ özel]",
            "[özel ]",
            "[o\u0308zel]",
            "[ö\nzel]",
            "[ö​zel]",
            "[ö zel]",
        ]
        for mark in variants:
            with self.subTest(mark=ascii(mark)):
                cut = icerik._cut_private("açık kısım\n" + mark + "\nçok gizli sır")
                self.assertIn("açık", cut)
                self.assertNotIn("gizli", cut)

    def test_cut_private_prose_with_ozel_survives(self):
        text = "gençler [özel konumdaki] görevde ve [özel olarak] seçildi"
        self.assertEqual(icerik._cut_private(text), text)

    def test_private_cut_ascii_variant_end_to_end(self):
        public = "açık kısım notu burada yer alır "
        self._write("notlar/gizli.md", public * 10 + "\n[ozel]\nçok gizli sır")
        self._build()
        self.assertEqual(icerik.search(self.db, "çok gizli sır", 10), [])
        results = icerik.search(self.db, "açık kısım", 10)
        self.assertEqual(len(results), 1)

    def test_cekirdek_with_turkish_c_is_excluded(self):
        self._write("ok.md", "aranan kelime normal dosya")
        self._write("ÇEKİRDEK.md", "aranan kelime gizli çekirdek")
        self._build()
        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 1)
        self.assertIn("ok.md", paths[0])

    def test_cekirdek_directory_is_pruned_entirely(self):
        """Gizli adlı bir dizin bütünüyle atlanmalı, yalnız dosyaları değil.

        `git` gizli dizini yoksayar; walker yalnız dosya adına baksaydı
        `cekirdek/notes.md` indekse girerdi (ölçüldü). Dizin budaması bu yüzden
        ayrıca ölçülür — `is_private_name`'i kaldırmak bu testi düşürmeli.
        """
        self._write("normal/notes.md", "aranan kelime normal dizin")
        self._write("cekirdek/notes.md", "aranan kelime gizli dizin")
        self._write("CEKIRDEK.md", "aranan kelime gizli dosya")
        self._build()
        results = icerik.search(self.db, "aranan kelime", 10)
        paths = [row[1] for row in results]
        self.assertEqual(len(paths), 1, paths)
        self.assertIn("normal/notes.md", paths[0])

    def test_snippet_counts_pdf_pages_before_match(self):
        text = "birinci sayfa metni\n\x0c\naranan kelime ikinci sayfada"
        snippet, page = icerik._snippet(text, ["aranan", "kelime"], ".pdf")
        self.assertEqual(page, 2)
        self.assertIn("aranan kelime", snippet)
        _, plain_page = icerik._snippet(text, ["aranan", "kelime"], ".md")
        self.assertIsNone(plain_page)

    def test_read_text_uses_utf16_only_with_bom(self):
        bom_path = self.home / "bom.md"
        bom_path.write_bytes(b"\xff\xfeh\x00i\x00")
        self.assertEqual(icerik._read_text(bom_path), "hi")
        latin_path = self.home / "latin.md"
        latin_path.write_bytes("düz metin burada".encode("latin-1"))
        self.assertIn("düz", icerik._read_text(latin_path))

    def test_search_missing_index_fails_cleanly(self):
        proc = subprocess.run(
            [sys.executable, str(Path(icerik.__file__).resolve()),
             "search", str(self.base / "yok.sqlite3"), "sevgi", "5"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)

    def test_update_writes_row_count(self):
        self._write("notlar/a.md", "aranan kelime burada açıkça geçmektedir")
        self._build()
        self._update()
        connection = sqlite3.connect(self.db)
        try:
            value = connection.execute(
                "SELECT value FROM metadata WHERE key='row_count'"
            ).fetchone()[0]
            total = connection.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(int(value), total)

    def test_empty_query_prints_hint(self):
        self._write("notlar/a.md", "tamamen ilgisiz bir metin parçası")
        self._build()
        proc = subprocess.run(
            [sys.executable, str(Path(icerik.__file__).resolve()),
             "search", str(self.db), "mi", "5"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Sonuç yok.", proc.stdout)
        self.assertIn("İpucu", proc.stderr)

    def test_size_changed_detects_growth_and_loss(self):
        path = self._write("notlar/a.md", "kısa")
        size = path.stat().st_size
        self.assertFalse(icerik._size_changed(path, size))
        path.write_text("çok daha uzun bir içerik parçası", encoding="utf-8")
        self.assertTrue(icerik._size_changed(path, size))
        path.unlink()
        self.assertTrue(icerik._size_changed(path, size))

    def test_update_lock_blocks_second_writer(self):
        self._write("notlar/a.md", "aranan kelime burada açıkça geçmektedir")
        self._build()
        lock = self.db.parent / ".icerik.lock"
        descriptor = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            proc = subprocess.run(
                [sys.executable, str(Path(icerik.__file__).resolve()),
                 "update", str(self.db), "--home", str(self.home),
                 "--icloud-root", str(self.icloud)],
                capture_output=True, text=True, check=False,
            )
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("sürüyor", proc.stderr)

    def test_backup_kept_and_pruned(self):
        self._write("notlar/a.md", "aranan kelime burada açıkça geçmektedir")
        self._build()
        self._update()
        backup_dir = self.db.parent / "yedekler"
        single = backup_dir / icerik.BACKUP_NAME
        self.assertTrue(single.is_file())
        self.assertEqual(len(sorted(backup_dir.glob("icerik-*.sqlite3"))), 1)
        first_mtime = single.stat().st_mtime_ns
        self._update()
        self.assertEqual(len(sorted(backup_dir.glob("icerik-*.sqlite3"))), 1)
        self.assertEqual(single.stat().st_mtime_ns, first_mtime)
        ancient = first_mtime - 26 * 3600 * 1_000_000_000
        os.utime(single, ns=(ancient, ancient))
        self._update()
        current = sorted(backup_dir.glob("icerik-*.sqlite3"))
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0].name, icerik.BACKUP_NAME)
        self.assertGreater(current[0].stat().st_mtime_ns, ancient)
        self.assertEqual(current[0].stat().st_mode & 0o777, 0o600)
        connection = sqlite3.connect(current[0])
        try:
            total = connection.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        finally:
            connection.close()
        self.assertGreater(total, 0)

    def test_backup_cleans_legacy_timestamped_files(self):
        self._write("notlar/a.md", "aranan kelime burada açıkça geçmektedir")
        self._build()
        backup_dir = self.db.parent / "yedekler"
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        legacy = backup_dir / "icerik-20200101-000000.sqlite3"
        legacy.write_bytes(b"sahte")
        self._update()
        single = backup_dir / icerik.BACKUP_NAME
        self.assertTrue(single.is_file())
        self.assertFalse(legacy.exists())
        self.assertEqual(len(sorted(backup_dir.glob("icerik-*.sqlite3"))), 1)

    def test_secure_logs_defaults_to_home_logs_dir(self):
        fake_home = self.base / "ev"
        log_dir = fake_home / "Library" / "Logs" / "Exocortex"
        log_dir.mkdir(parents=True)
        log = log_dir / "content-refresh.log"
        log.write_text("x", encoding="utf-8")
        os.chmod(log, 0o644)
        with mock.patch("pathlib.Path.home", return_value=fake_home):
            icerik._secure_logs()
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_secure_logs_tightens_permissions(self):
        log_dir = self.base / "logs"
        log_dir.mkdir()
        first = log_dir / "content-refresh.log"
        second = log_dir / "content-update.log"
        first.write_text("x", encoding="utf-8")
        second.write_text("y", encoding="utf-8")
        os.chmod(first, 0o644)
        os.chmod(second, 0o644)
        icerik._secure_logs(log_dir)
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)
        icerik._secure_logs(self.base / "yok")
        icerik._secure_logs(log_dir / "content-refresh.log")

    def test_schema_v3_has_weighted_title_column(self):
        self._write("notlar/a.md", "aranan kelime burada açıkça geçmektedir")
        self._build()
        connection = sqlite3.connect(self.db)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            columns = [
                row[1] for row in connection.execute("PRAGMA table_info(docs)")
            ]
            fts_columns = [
                row[1]
                for row in connection.execute("PRAGMA table_info(content_fts)")
            ]
        finally:
            connection.close()
        self.assertEqual(version, 3)
        self.assertIn("title", columns)
        self.assertIn("title", fts_columns)
        self.assertIn("norm_text", fts_columns)

    def test_title_hit_outranks_body_only_hit(self):
        self._write("a.md", "kestane şekeri çok lezzetlidir ve herkes sever")
        padding = " ".join(["dolgu"] * 80)
        self._write("b.md", padding + " kestane burada geçiyor")
        self._build()
        connection = sqlite3.connect(self.db)
        try:
            rows = icerik._query_rows(connection, '"kestane"', 10, 3)
        finally:
            connection.close()
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0][2].endswith("a.md"))
        self.assertTrue(rows[1][2].endswith("b.md"))

    def test_update_migrates_v2_index(self):
        path = self._write(
            "notlar/a.md", "aranan kelime burada açıkça geçmektedir"
        )
        text = icerik._read_text(path)
        norm = icerik.normalize(text)
        file_stat = path.stat(follow_symlinks=False)
        digest = icerik.hashlib.sha256(norm.encode("utf-8")).hexdigest()
        connection = sqlite3.connect(self.db)
        try:
            connection.execute(
                "CREATE TABLE docs ("
                "id INTEGER PRIMARY KEY, source TEXT NOT NULL, path TEXT NOT NULL, "
                "ext TEXT NOT NULL, size_text TEXT NOT NULL, mtime_ns INTEGER NOT NULL, "
                "content_hash TEXT NOT NULL, text TEXT NOT NULL, norm_text TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO docs(source, path, ext, size_text, mtime_ns, "
                "content_hash, text, norm_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("MAC", str(path), ".md", str(file_stat.st_size),
                 file_stat.st_mtime_ns, digest, text, norm),
            )
            connection.execute(
                "CREATE VIRTUAL TABLE content_fts USING "
                "fts5(norm_text, content='docs', content_rowid='id')"
            )
            connection.execute(
                "INSERT INTO content_fts(rowid, norm_text) VALUES (1, ?)",
                (norm,),
            )
            connection.execute(
                "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES "
                "('schema_version', '2'), ('row_count', '1')"
            )
            connection.execute("PRAGMA user_version=2")
            connection.commit()
        finally:
            connection.close()
        stats = self._update()
        self.assertEqual(stats["added"], 0)
        connection = sqlite3.connect(self.db)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            title = connection.execute("SELECT title FROM docs").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(version, 3)
        self.assertIn("aranan", title)
        results = icerik.search(self.db, "aranan kelime", 10)
        self.assertEqual(len(results), 1)

    def test_snippet_returns_deep_match_within_cap(self):
        body = "dolgu\n" * 316666
        self._write("derin.md", body + "iğne burada geçiyor\n")
        self._build()
        results = icerik.search(self.db, "iğne", 10)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0][1].endswith("derin.md"))
        self.assertIn("iğne", results[0][4])

    def test_snippet_empty_but_path_returned_beyond_cap(self):
        body = "dolgu\n" * 600000
        self._write("derin.md", body + "iğne burada geçiyor\n")
        self._build()
        results = icerik.search(self.db, "iğne", 10)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0][1].endswith("derin.md"))
        self.assertEqual(results[0][4], "")

    def test_private_cut_holds_with_dotted_capitals_end_to_end(self):
        prefix = "İSTANBUL " * 30
        self._write("notlar/gizli.md", prefix + "açık kısım\n[özel]\nçok gizli sır")
        self._build()
        self.assertEqual(icerik.search(self.db, "çok gizli sır", 10), [])
        results = icerik.search(self.db, "açık kısım", 10)
        self.assertEqual(len(results), 1)


class ExocortexPythonDevretmeTests(unittest.TestCase):
    """EXOCORTEX_PYTHON: eski yorumlayıcıdan daha yenisine devretme.

    Bu özellik 2026-12-05'te kod olarak eklendi ama testsiz kaldı.
    Devretme bir süreç değiştirme (os.execv) olduğu için yanlış yazılırsa
    sonsuz döngü ya da sessiz ölüm üretir; bu yüzden her dal ayrı sınanır.
    """

    def test_env_yoksa_devretmez(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EXOCORTEX_PYTHON", None)
            with mock.patch("os.execv") as execv:
                icerik._exocortex_python_ile_gec()
                execv.assert_not_called()

    def test_bos_env_devretmez(self):
        with mock.patch.dict(os.environ, {"EXOCORTEX_PYTHON": ""}):
            with mock.patch("os.execv") as execv:
                icerik._exocortex_python_ile_gec()
                execv.assert_not_called()

    def test_kendini_gosterirse_devretmez(self):
        """Sonsuz döngü koruması: EXOCORTEX_PYTHON zaten çalışan yorumlayıcıysa dur."""
        with mock.patch.dict(os.environ, {"EXOCORTEX_PYTHON": sys.executable}):
            with mock.patch("os.execv") as execv:
                icerik._exocortex_python_ile_gec()
                execv.assert_not_called()

    def test_symlink_uzerinden_kendini_gosterirse_devretmez(self):
        """realpath karşılaştırması symlink'i çözer; aynı yorumlayıcı iki yoldan gelirse döngü olmaz."""
        with tempfile.TemporaryDirectory() as tmp:
            bag = Path(tmp) / "ben"
            bag.symlink_to(sys.executable)
            with mock.patch.dict(os.environ, {"EXOCORTEX_PYTHON": str(bag)}):
                with mock.patch("os.execv") as execv:
                    icerik._exocortex_python_ile_gec()
                    execv.assert_not_called()

    def test_farkli_yorumlayiciya_devreder(self):
        with tempfile.TemporaryDirectory() as tmp:
            sahte = Path(tmp) / "python9"
            sahte.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            sahte.chmod(0o755)
            with mock.patch.dict(
                os.environ, {"EXOCORTEX_PYTHON": str(sahte)}
            ):
                with mock.patch("os.execv") as execv:
                    icerik._exocortex_python_ile_gec()
                    execv.assert_called_once()
                    hedef, argumanlar = execv.call_args[0]
                    self.assertEqual(hedef, str(sahte))
                    self.assertEqual(argumanlar[0], str(sahte))
                    self.assertEqual(argumanlar[1:], sys.argv)

    def test_path_te_bulunmayan_yorumlayici_sessiz_gecer(self):
        with mock.patch.dict(
            os.environ, {"EXOCORTEX_PYTHON": "bu-yorumlayici-yok-12345"}
        ):
            with mock.patch("os.execv") as execv:
                icerik._exocortex_python_ile_gec()
                execv.assert_not_called()

    def test_execv_oserror_atarsa_sessiz_gecer(self):
        with tempfile.TemporaryDirectory() as tmp:
            sahte = Path(tmp) / "python9"
            sahte.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            sahte.chmod(0o755)
            with mock.patch.dict(
                os.environ, {"EXOCORTEX_PYTHON": str(sahte)}
            ):
                with mock.patch("os.execv", side_effect=OSError("boom")):
                    icerik._exocortex_python_ile_gec()  # istisna sızmamalı


if __name__ == "__main__":
    unittest.main()
