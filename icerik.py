#!/usr/bin/env python3
"""Exocortex içerik indeksi: desteklenen belgelerden metin çıkarır ve aranabilir yapar.

Komutlar:
    icerik.py build <icerik.sqlite3> [--home PATH] [--icloud-root PATH] [--max-docs N]
    icerik.py search <icerik.sqlite3> <soru> <sınır>
    icerik.py normalize <metin>
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import html
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

from ortak import home_root


# Path.stat(follow_symlinks=...) 3.10'da geldi; altında _iter_content çöker.
MIN_PYTHON = (3, 10)


def _exocortex_python_ile_gec() -> None:
    """EXOCORTEX_PYTHON daha yeni bir yorumlayıcıysa süreci ona devret."""
    hedef = os.environ.get("EXOCORTEX_PYTHON")
    if not hedef:
        return
    aday = shutil.which(hedef)
    if not aday:
        return
    try:
        if os.path.realpath(aday) == os.path.realpath(sys.executable):
            return
        os.execv(aday, [aday, *sys.argv])
    except OSError:
        return


SCHEMA_VERSION = 3
SUPPORTED_SCHEMA_VERSIONS = {1, 2, SCHEMA_VERSION}
TITLE_WEIGHT = 2.0
BODY_WEIGHT = 1.0
BATCH_SIZE = 500
MAX_BYTES = 50 * 1024 * 1024
MIN_NORM_LEN = 20
SNIPPET_MAX = 600
SNIPPET_TEXT_CAP = 2_000_000


TEXT_EXTS = {
    ".md", ".markdown", ".txt", ".text", ".org", ".log", ".csv", ".tsv",
    ".json", ".jsonc", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".tex", ".bib", ".rst", ".py", ".js", ".ts", ".jsx", ".tsx", ".sh",
    ".zsh", ".bash", ".sql", ".xml", ".rss", ".css", ".scss",
}
TEXTUTIL_EXTS = {".docx", ".doc", ".rtf"}
HTML_EXTS = {".html", ".htm"}
PDF_EXTS = {".pdf"}

SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache", ".npm",
    "site-packages", "dist-packages",
    ".Trash", ".Trashes", ".coverage", ".next", ".nuxt", ".turbo", ".expo",
    ".dart_tool", "dist", "build", ".idea", ".Spotlight-V100", ".fseventsd",
    ".DocumentRevisions-V100", ".TemporaryItems", ".MobileBackups",
    ".PKInstallSandboxManager", ".zsh_sessions",
    "__MACOSX", "miniforge",
}

SKIP_DIR_SUFFIXES = (
    ".photoslibrary", ".app", ".bundle", ".framework", ".xcodeproj",
    ".xcworkspace", ".playground", ".dSYM", ".xctest", ".plugin",
)

PRIVATE_FILES = ("CEKIRDEK.md",)


def is_private_name(name: str) -> bool:
    """Dosya adı gizli mi? Tek karar noktası burasıdır.

    `normalize()` Türkçe diakritikleri, büyük/küçük harfi ve `_`/`-`
    ayırıcılarını düzleştirir; bu yüzden `CEKIRDEK.md`, `cekirdek.md`,
    `ÇEKİRDEK.md` ve `02_CEKIRDEK.md.md` aynı kapıya düşer.

    `.gitignore` bu kuralı birebir ifade edemez (Unicode normalizasyonu yok);
    oradaki desen yalnız kolaylık ağıdır. Garanti `test_saglik.py`'deki
    izlenen-dosya kontrolüdür.
    """
    return name in PRIVATE_FILES or "cekirdek" in normalize(name)


def is_private_path(relative_path: str) -> bool:
    """Göreli bir yolun herhangi bir bileşeni gizli mi?

    `is_private_name()` tek ada bakar; bir yol `cekirdek/notes.md` gibi gizli
    bir dizin içinde olabilir. `git` gizli dizini bütünüyle yoksayar, bu yüzden
    yol karşılaştırması da bileşen bileşen yapılır — yalnız son ada bakmak
    `cekirdek/notes.md`'yi kaçırırdı (ölçüldü).
    """
    return any(part and is_private_name(part) for part in relative_path.split("/"))


QUESTION_WORDS = frozenset({
    "ne", "nedir", "nerede", "nerde", "hangi", "hangisi",
    "nasil", "neden", "niye", "kac", "kim", "kimin", "kimde",
    "mi", "mu",
})


class IcerikError(RuntimeError):
    """Bir içerik indeksi güvenli biçimde kurulamadı veya kullanılamadı."""


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path.expanduser())))


def _is_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False


def normalize(text: str) -> str:
    """Türkçe büyük/küçük, diakritik ve tire/alt çizgi farklarını giderir."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = text.replace("ı", "i")
    text = text.replace("_", " ").replace("-", " ")
    return " ".join(text.split())


_PRIVATE_MARK = re.compile(r"\[\s*o\s*z\s*e\s*l\s*\]", re.IGNORECASE)
_PRIVATE_Z = re.compile(r"[zZŽžŹźｚＺ]")
_CF_INVISIBLE = "\u200b\u200c\u200d\ufeff"


def _fold_with_map(text: str) -> tuple[str, list[int]]:
    folded: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        for part in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(part):
                continue
            if part in _CF_INVISIBLE:
                continue
            for piece in part.lower():
                folded.append(piece)
                positions.append(index)
    return "".join(folded), positions


def _title_of(text: str) -> str:
    return normalize(text[:300])


def _migrate_v2_to_v3(connection) -> None:
    columns = [row[1] for row in connection.execute("PRAGMA table_info(docs)")]
    if "title" not in columns:
        connection.execute(
            "ALTER TABLE docs ADD COLUMN title TEXT NOT NULL DEFAULT ''"
        )
    connection.executemany(
        "UPDATE docs SET title = ? WHERE id = ?",
        [
            (_title_of(head), doc_id)
            for doc_id, head in connection.execute(
                "SELECT id, substr(text, 1, 300) FROM docs"
            )
        ],
    )
    connection.execute("DROP TABLE IF EXISTS content_fts")
    connection.execute(
        "CREATE VIRTUAL TABLE content_fts USING "
        "fts5(title, norm_text, content='docs', content_rowid='id')"
    )
    connection.execute("INSERT INTO content_fts(content_fts) VALUES ('rebuild')")
    connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def _size_changed(path: Path, size: int) -> bool:
    try:
        return path.stat(follow_symlinks=False).st_size != size
    except OSError:
        return True


def _cut_private(text: str) -> str:
    if not _PRIVATE_Z.search(text):
        return text
    folded, positions = _fold_with_map(text)
    match = _PRIVATE_MARK.search(folded)
    if match is not None:
        text = text[: positions[match.start()]]
    return text


def _env_path(name: str, default: Path) -> Path:
    """Ortam değişkeniyle geçersiz kılınabilen yol."""
    value = os.environ.get(name)
    if value:
        return Path(value).expanduser()
    return default


def exocortex_root(home: Path) -> Path:
    """İndeks kökü: EXOCORTEX_ROOT, yoksa <home>/Exocortex."""
    return _env_path("EXOCORTEX_ROOT", home / "Exocortex")


def default_icloud_root(home: Path | None = None) -> Path:
    """iCloud kökü: EXOCORTEX_ICLOUD, yoksa ~/Library/Mobile Documents/com~apple~CloudDocs."""
    home = home or Path.home()
    return _env_path(
        "EXOCORTEX_ICLOUD",
        home / "Library" / "Mobile Documents" / "com~apple~CloudDocs",
    )


def default_log_dir(home: Path | None = None) -> Path:
    """Günlük dizini: EXOCORTEX_LOGS, yoksa ~/Library/Logs/Exocortex."""
    home = home or Path.home()
    return _env_path("EXOCORTEX_LOGS", home / "Library" / "Logs" / "Exocortex")


def _read_text(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    for encoding in ("utf-8", "utf-16"):
        if encoding == "utf-16" and not data.startswith(
            (b"\xff\xfe", b"\xfe\xff")
        ):
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _run_tool(tool: str, fallback: str, args: list[str]) -> str:
    executable = shutil.which(tool) or fallback
    try:
        proc = subprocess.run(
            [executable, *args], capture_output=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", errors="replace")


def _read_pdf(path: Path) -> str:
    return _run_tool(
        "pdftotext",
        "/opt/homebrew/bin/pdftotext",
        ["-enc", "UTF-8", str(path), "-"],
    )


def _read_textutil(path: Path) -> str:
    return _run_tool(
        "textutil",
        "/usr/bin/textutil",
        ["-convert", "txt", "-stdout", str(path)],
    )


def _read_html(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text)


def _handler_for(ext: str):
    if ext in TEXT_EXTS:
        return _read_text
    if ext in PDF_EXTS:
        return _read_pdf
    if ext in TEXTUTIL_EXTS:
        return _read_textutil
    if ext in HTML_EXTS:
        return _read_html
    return None


def _is_file_quietly(path: Path) -> bool:
    """Erişilemeyen yolda False döner.

    Python 3.13 öncesinde ``Path.is_file()`` izin hatasını yutmaz ve
    ``PermissionError`` fırlatır; 3.13+ yutar. İki davranışta da aynı sonucu
    almak için burada açıkça yakalıyoruz.
    """
    try:
        return path.is_file()
    except OSError:
        return False


def _iter_content(source, root, excluded_roots, skipped):
    try:
        root_stat = root.stat(follow_symlinks=False)
    except OSError as exc:
        raise IcerikError(f"{source} kaynağı erişilemiyor ({type(exc).__name__}).") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise IcerikError(f"{source} kaynağı bir klasör değil.")

    def on_error(error: OSError) -> None:
        skipped.append((source, getattr(error, "filename", str(error))))

    for current, directory_names, file_names in os.walk(
        root, topdown=True, onerror=on_error, followlinks=False
    ):
        current_path = Path(current)
        kept: list[str] = []
        for name in directory_names:
            directory = current_path / name
            if directory.is_symlink():
                continue
            if name in SKIP_DIRS or name.endswith(SKIP_DIR_SUFFIXES):
                continue
            if _is_file_quietly(directory / "pyvenv.cfg"):
                continue
            # Gizli adlı bir dizin bütünüyle atlanır: `git` de öyle yapar
            # (`.gitignore` deseni dizin bileşenine uyar). Yalnız dosya adına
            # bakmak, `cekirdek/` açıldığında içindekileri indekse sokardı.
            if is_private_name(name):
                continue
            if any(_is_within(directory, excluded) for excluded in excluded_roots):
                continue
            kept.append(name)
        directory_names[:] = sorted(kept)

        for name in sorted(file_names):
            path = current_path / name
            if is_private_name(name):
                continue
            try:
                file_stat = path.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(file_stat.st_mode):
                continue
            yield path


def _build_staged(staged_db, roots, max_docs):
    connection = sqlite3.connect(staged_db)
    connection.execute("PRAGMA journal_mode=MEMORY")
    connection.execute("PRAGMA synchronous=OFF")
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(
        "CREATE TABLE docs ("
        "id INTEGER PRIMARY KEY, source TEXT NOT NULL, path TEXT NOT NULL, "
        "ext TEXT NOT NULL, size_text TEXT NOT NULL, mtime_ns INTEGER NOT NULL, "
        "content_hash TEXT NOT NULL, text TEXT NOT NULL, norm_text TEXT NOT NULL, "
        "title TEXT NOT NULL)"
    )
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE content_fts USING "
            "fts5(title, norm_text, content='docs', content_rowid='id')"
        )
    except sqlite3.OperationalError as exc:
        raise IcerikError("Bu Python SQLite derlemesinde FTS5 desteği yok.") from exc
    connection.execute(
        "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )

    docs: list[tuple] = []
    fts: list[tuple[int, str, str]] = []
    row_count = 0
    skipped_empty = 0
    skipped_size = 0
    skipped_dirs: list[tuple[str, str]] = []

    def flush() -> None:
        nonlocal docs, fts
        if docs:
            connection.executemany(
                "INSERT INTO docs(source, path, ext, size_text, mtime_ns, "
                "content_hash, text, norm_text, title) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                docs,
            )
            connection.executemany(
                "INSERT INTO content_fts(rowid, title, norm_text) VALUES (?, ?, ?)",
                fts,
            )
            docs = []
            fts = []

    for source, root, excluded_roots in roots:
        for path in _iter_content(source, root, excluded_roots, skipped_dirs):
            ext = path.suffix.lower()
            handler = _handler_for(ext)
            if handler is None:
                continue
            try:
                file_stat = path.stat(follow_symlinks=False)
            except OSError:
                continue
            size = file_stat.st_size
            if source == "ICLOUD" and size > 0 and file_stat.st_blocks == 0:
                skipped_empty += 1
                continue
            if size > MAX_BYTES:
                skipped_size += 1
                continue
            text = handler(path)
            if not text:
                skipped_empty += 1
                continue
            text = _cut_private(text)
            norm = normalize(text)
            if len(norm) < MIN_NORM_LEN:
                skipped_empty += 1
                continue

            digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
            title = _title_of(text)
            row_count += 1
            if row_count % 5000 == 0:
                print(f"  ... {row_count} belge", file=sys.stderr, flush=True)
            docs.append(
                (
                    source, str(path), ext, str(size),
                    file_stat.st_mtime_ns, digest, text, norm, title,
                )
            )
            fts.append((row_count, title, norm))
            if len(docs) >= BATCH_SIZE:
                flush()
            if max_docs and row_count >= max_docs:
                break
        if max_docs and row_count >= max_docs:
            break

    flush()
    metadata = {
        "schema_version": str(SCHEMA_VERSION),
        "row_count": str(row_count),
    }
    connection.executemany(
        "INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items()
    )
    connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    connection.commit()
    connection.close()
    return {"row_count": row_count, "skipped_empty": skipped_empty,
            "skipped_size": skipped_size, "skipped_dirs": skipped_dirs}


def build(icerik_path: Path, home: Path, icloud_root: Path, max_docs: int | None):
    icerik_path = _absolute(icerik_path)
    home = _absolute(home)
    icloud_root = _absolute(icloud_root)
    _maybe_backup(icerik_path)

    roots = (
        ("MAC", home, (icloud_root, home / "Library", exocortex_root(home) / "00-INDEKS")),
        ("ICLOUD", icloud_root, ()),
    )

    icerik_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, staged_name = tempfile.mkstemp(
        prefix=f".{icerik_path.name}.", suffix=".building", dir=icerik_path.parent
    )
    os.close(descriptor)
    os.chmod(staged_name, 0o600)
    staged = Path(staged_name)
    try:
        stats = _build_staged(staged, roots, max_docs)
        skipped_dirs = stats.get("skipped_dirs", [])
        if skipped_dirs:
            print(
                f"UYARI: {len(skipped_dirs)} klasör okunamadı; indeks eksik olabilir "
                "(Tam Disk Erişimi gerekli olabilir). İlk örnekler:",
                file=sys.stderr,
            )
            for source, path in skipped_dirs[:5]:
                print(f"  - [{source}] {path}", file=sys.stderr)
        verify = sqlite3.connect(staged.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            integrity = verify.execute("PRAGMA integrity_check").fetchone()[0]
            version = verify.execute("PRAGMA user_version").fetchone()[0]
        finally:
            verify.close()
        if integrity != "ok" or version != SCHEMA_VERSION:
            raise IcerikError("Yeni içerik indeksi doğrulanamadı.")
        os.replace(staged, icerik_path)
        return stats
    finally:
        staged.unlink(missing_ok=True)


def update(icerik_path: Path, home: Path, icloud_root: Path):
    icerik_path = _absolute(icerik_path)
    home = _absolute(home)
    icloud_root = _absolute(icloud_root)
    _maybe_backup(icerik_path)

    if not icerik_path.is_file():
        raise IcerikError("İçerik indeksi yok; önce build çalıştırın.")

    roots = (
        ("MAC", home, (icloud_root, home / "Library", exocortex_root(home) / "00-INDEKS")),
        ("ICLOUD", icloud_root, ()),
    )

    connection = sqlite3.connect(icerik_path)
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.execute("PRAGMA synchronous=NORMAL")
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 2:
            _migrate_v2_to_v3(connection)
            connection.commit()
            version = SCHEMA_VERSION
        if version != SCHEMA_VERSION:
            raise IcerikError(
                f"İçerik indeksi sürümü {version}; güncelleme için yeniden build gerekli."
            )

        existing = {
            row[0]: (row[1], row[2], row[3])
            for row in connection.execute(
                "SELECT path, mtime_ns, size_text, id FROM docs"
            )
        }

        seen: set[str] = set()
        seen_by_source: dict[str, int] = {}
        walk_errors: set[str] = set()
        changed: list[tuple] = []
        skipped_empty = 0
        skipped_size = 0
        skipped_race = 0
        skipped_dirs: list[tuple[str, str]] = []

        for source, root, excluded_roots in roots:
            before = len(seen)
            for path in _iter_content(source, root, excluded_roots, skipped_dirs):
                ext = path.suffix.lower()
                handler = _handler_for(ext)
                if handler is None:
                    continue
                try:
                    file_stat = path.stat(follow_symlinks=False)
                except OSError:
                    walk_errors.add(source)
                    continue
                key = str(path)
                seen.add(key)
                size = file_stat.st_size
                mtime = file_stat.st_mtime_ns
                old = existing.get(key)
                if old is not None and old[0] == mtime and old[1] == str(size):
                    continue
                if source == "ICLOUD" and size > 0 and file_stat.st_blocks == 0:
                    skipped_empty += 1
                    continue
                if size > MAX_BYTES:
                    skipped_size += 1
                    continue
                text = handler(path)
                if _size_changed(path, size):
                    skipped_race += 1
                    continue
                if not text:
                    skipped_empty += 1
                    continue
                text = _cut_private(text)
                norm = normalize(text)
                if len(norm) < MIN_NORM_LEN:
                    skipped_empty += 1
                    continue
                changed.append((key, source, ext, size, mtime, text, norm))
            seen_by_source[source] = len(seen) - before

        walk_errors |= {entry[0] for entry in skipped_dirs}
        existing_sources = {
            row[0]: row[1]
            for row in connection.execute("SELECT path, source FROM docs")
        }
        guarded_sources = sorted(
            source
            for source, count in seen_by_source.items()
            if count == 0
            and source in walk_errors
            and any(src == source for src in existing_sources.values())
        )
        deleted = [
            key
            for key in existing
            if key not in seen
            and existing_sources.get(key) not in guarded_sources
        ]

        if not changed and not deleted:
            return {
                "added": 0, "changed": 0, "removed": 0,
                "skipped_empty": skipped_empty, "skipped_size": skipped_size,
                "skipped_dirs": skipped_dirs, "removed_sample": [],
                "guarded_sources": guarded_sources, "skipped_race": skipped_race,
            }

        added_count = 0
        changed_count = 0
        connection.execute("BEGIN IMMEDIATE")
        try:
            for key in deleted:
                connection.execute(
                    "DELETE FROM docs WHERE id = ?", (existing[key][2],)
                )
            for key, source, ext, size, mtime, text, norm in changed:
                old = existing.get(key)
                if old is not None:
                    connection.execute(
                        "DELETE FROM docs WHERE id = ?", (old[2],)
                    )
                    changed_count += 1
                else:
                    added_count += 1
                digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
                connection.execute(
                    "INSERT INTO docs(source, path, ext, size_text, mtime_ns, "
                    "content_hash, text, norm_text, title) VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (source, key, ext, str(size), mtime, digest, text, norm,
                     _title_of(text)),
                )
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES "
                "('row_count', (SELECT COUNT(*) FROM docs)) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
            connection.execute(
                "INSERT INTO content_fts(content_fts) VALUES ('rebuild')"
            )
            connection.commit()
        except sqlite3.Error:
            connection.rollback()
            raise

        return {
            "added": added_count, "changed": changed_count,
            "removed": len(deleted),
            "skipped_empty": skipped_empty, "skipped_size": skipped_size,
            "skipped_dirs": skipped_dirs, "removed_sample": deleted[:20],
            "guarded_sources": guarded_sources, "skipped_race": skipped_race,
        }
    finally:
        connection.close()


def _query_rows(connection, match: str, limit: int, version: int):
    if version >= 3:
        scoped = "{title norm_text} : " + match
        rank = f"bm25(content_fts, {TITLE_WEIGHT}, {BODY_WEIGHT})"
    else:
        scoped = match
        rank = "bm25(content_fts)"
    return connection.execute(
        "SELECT d.id, d.source, d.path, d.ext, substr(d.text, 1, 300), "
        f"d.content_hash, {rank} "
        "FROM content_fts AS f JOIN docs AS d ON d.id = f.rowid "
        f"WHERE content_fts MATCH ? ORDER BY {rank} LIMIT ?",
        (scoped, limit),
    ).fetchall()


def _snippet(text: str, tokens: list[str], ext: str):
    lines = text.splitlines()
    match_index = None
    for index, line in enumerate(lines):
        norm_line = normalize(line)
        if any(token in norm_line for token in tokens):
            match_index = index
            break
    if match_index is None:
        return "", None

    start = max(0, match_index - 2)
    end = min(len(lines), match_index + 3)
    snippet = "\n".join(lines[start:end]).strip()
    if len(snippet) > SNIPPET_MAX:
        snippet = snippet[:SNIPPET_MAX].rstrip() + "…"

    page = None
    if ext == ".pdf":
        offset = sum(len(line) + 1 for line in lines[:match_index])
        page = text.count("\f", 0, offset) + 1
    return snippet, page


_DOC_EXTS = {
    ".md", ".markdown", ".txt", ".text", ".org", ".log", ".pdf", ".docx",
    ".doc", ".rtf", ".tex", ".bib", ".rst",
}
_MID_EXTS = {".csv", ".tsv", ".ini", ".cfg", ".conf", ".yaml", ".yml", ".toml"}


def _ext_priority(ext: str) -> int:
    if ext in _DOC_EXTS:
        return 0
    if ext in _MID_EXTS:
        return 1
    return 2


def _query_tokens(query: str) -> list[str]:
    tokens = [t for t in normalize(query).split() if len(t) >= 2]
    cleaned = [re.sub(r"[^a-z0-9ı]", "", token) for token in tokens]
    return [t for t in cleaned if len(t) >= 2 and t not in QUESTION_WORDS]


def search(icerik_path: Path, query: str, limit: int, dedup: bool = True):
    connection = None
    try:
        connection = sqlite3.connect(
            icerik_path.resolve().as_uri() + "?mode=ro", uri=True
        )
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in SUPPORTED_SCHEMA_VERSIONS:
            raise IcerikError("İçerik indeksi sürümü desteklenmiyor.")
        tokens = _query_tokens(query)
        if not tokens:
            return []

        pool = max(limit * 40, 200)
        best: dict[int, tuple[int, tuple]] = {}

        def merge(rows: list[tuple[int, tuple]]) -> None:
            for priority, row in rows:
                existing = best.get(row[0])
                if existing is None or priority < existing[0]:
                    best[row[0]] = (priority, row)

        def tiers(active: list[str], full: bool) -> list[tuple[int, tuple]]:
            rows: list[tuple[int, tuple]] = []
            phrase = '"' + " ".join(active) + '"'
            phrase_priority = 0 if full else (1 if len(active) > 1 else 4)
            for row in _query_rows(connection, phrase, pool, version):
                rows.append((phrase_priority, row))

            if full:
                if len(active) > 1:
                    and_match = " ".join(f'"{token}"' for token in active)
                    for row in _query_rows(connection, and_match, pool, version):
                        rows.append((2, row))
                prefix_match = " ".join(f"{token}*" for token in active)
                for row in _query_rows(connection, prefix_match, pool, version):
                    rows.append((3, row))
            elif len(active) == 1:
                prefix_match = active[0] + "*"
                for row in _query_rows(connection, prefix_match, pool, version):
                    rows.append((4, row))
            return rows

        active = list(tokens)
        merge(tiers(active, True))
        while len(active) > 1 and not any(p <= 1 for p, _ in best.values()):
            active = active[:-1]
            merge(tiers(active, False))
        if not best and len(active) > 1:
            merge(tiers(active[:1], False))

        combined = [(row, priority) for priority, row in best.values()]
        has_phrase = any(p <= 1 for p, _ in best.values())
        boost_phrase = " ".join(active) if has_phrase else " ".join(tokens)
        topic_tokens = boost_phrase.split()

        def rank(item):
            row, priority = item
            head = normalize(row[4])
            phrase_boost = 2 if boost_phrase in head else 0
            topic_boost = 1 if all(t in head for t in topic_tokens) else 0
            canonical = 1 if "/.config/opencode/" in row[2] else 0
            return (
                _ext_priority(row[3]),
                -(phrase_boost + topic_boost),
                -canonical,
                priority,
                row[6],
            )

        combined.sort(key=rank)

        rows = []
        seen_hashes: set[str] = set()
        for row, _priority in combined:
            if dedup and row[5] in seen_hashes:
                continue
            seen_hashes.add(row[5])
            rows.append(row)
            if len(rows) >= limit:
                break

        full_texts: dict[int, str] = {}
        if rows:
            placeholders = ",".join("?" for _ in rows)
            for doc_id, text in connection.execute(
                "SELECT id, substr(text, 1, ?) FROM docs WHERE id IN ("
                + placeholders
                + ")",
                [SNIPPET_TEXT_CAP, *[row[0] for row in rows]],
            ):
                full_texts[doc_id] = text
    except sqlite3.Error as exc:
        raise IcerikError(f"İçerik indeksi sorgulanamadı: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()

    results = []
    base_tokens = [t for t in normalize(query).split() if len(t) >= 2]
    for doc_id, source, path, ext, _title, _hash, _score in rows:
        snippet, page = _snippet(full_texts.get(doc_id, _title), base_tokens, ext)
        results.append((source, path, ext, page, snippet))
    return results


def _print_search(results) -> None:
    for index, (source, path, ext, page, snippet) in enumerate(results, start=1):
        print(f"=== {index}. [{source}] {path}")
        if page is not None:
            print(f"    sayfa={page}")
        print("---")
        print(snippet)
        print()


BACKUP_NAME = "icerik-yedek.sqlite3"
BACKUP_MAX_AGE_SEC = 24 * 3600


def _legacy_backups(backup_dir: Path, single: Path) -> list[Path]:
    found: list[Path] = []
    try:
        entries = list(backup_dir.glob("icerik-*.sqlite3"))
    except OSError:
        return []
    for entry in entries:
        try:
            if entry.resolve() == single.resolve():
                continue
        except OSError:
            pass
        if entry.name != single.name:
            found.append(entry)
    return found


def _maybe_backup(db_path: Path) -> str | None:
    if not db_path.is_file():
        return None
    backup_dir = db_path.parent / "yedekler"
    single = backup_dir / BACKUP_NAME
    try:
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        for stale_tmp in backup_dir.glob(".icerik-yedek-tmp-*.sqlite3"):
            try:
                stale_tmp.unlink()
            except OSError:
                continue
        legacy = _legacy_backups(backup_dir, single)
        if single.is_file():
            for old in legacy:
                try:
                    old.unlink()
                except OSError:
                    continue
            if time.time() - single.stat().st_mtime < BACKUP_MAX_AGE_SEC:
                return None
        elif legacy:
            newest = max(legacy, key=lambda p: p.stat().st_mtime)
            if time.time() - newest.stat().st_mtime < BACKUP_MAX_AGE_SEC:
                try:
                    os.replace(newest, single)
                    os.chmod(single, 0o600)
                except OSError:
                    pass
                for old in _legacy_backups(backup_dir, single):
                    try:
                        old.unlink()
                    except OSError:
                        continue
                return None
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        tmp = backup_dir / f".icerik-yedek-tmp-{os.getpid()}-{stamp}.sqlite3"
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            destination = sqlite3.connect(tmp)
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, single)
        for old in _legacy_backups(backup_dir, single):
            try:
                old.unlink()
            except OSError:
                continue
    except (OSError, sqlite3.Error) as exc:
        try:
            if tmp.is_file():
                tmp.unlink()
        except (OSError, NameError):
            pass
        print(f"UYARI: yedek alınamadı ({type(exc).__name__}).", file=sys.stderr)
        return None
    print(f"Yedek alındı: {single.name}", file=sys.stderr)
    return single.name


def _secure_logs(log_dir: Path | None = None) -> None:
    target = log_dir or default_log_dir()
    try:
        entries = sorted(target.glob("*.log"))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_file() and not entry.is_symlink():
                os.chmod(entry, 0o600)
        except OSError:
            continue


@contextlib.contextmanager
def _exclusive_lock(db_path: Path):
    lock = db_path.parent / ".icerik.lock"
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise IcerikError(f"Kilit açılamadı ({type(exc).__name__}).") from exc
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise IcerikError(
                "Başka bir indeks işlemi sürüyor; sonra tekrar deneyin."
            )
        yield
    finally:
        os.close(descriptor)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Exocortex içerik indeksi.")
    subparsers = parser.add_subparsers(dest="command")

    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("db", type=Path)
    build_parser.add_argument(
        "--home",
        type=Path,
        default=home_root(),
        help="ana kök (varsayılan: EXOCORTEX_HOME ya da $HOME)",
    )
    build_parser.add_argument("--icloud-root", type=Path)
    build_parser.add_argument("--max-docs", type=int)

    update_parser = subparsers.add_parser("update")
    update_parser.add_argument("db", type=Path)
    update_parser.add_argument(
        "--home",
        type=Path,
        default=home_root(),
        help="ana kök (varsayılan: EXOCORTEX_HOME ya da $HOME)",
    )
    update_parser.add_argument("--icloud-root", type=Path)

    search_parser = subparsers.add_parser("search")
    search_parser.add_argument("db", type=Path)
    search_parser.add_argument("query")
    search_parser.add_argument("limit", type=int)
    search_parser.add_argument("--all", action="store_true", help="mükerrer kopyaları da göster")

    normalize_parser = subparsers.add_parser("normalize")
    normalize_parser.add_argument("text")

    args = parser.parse_args(arguments)

    if args.command == "normalize":
        print(normalize(args.text))
        return 0

    if args.command in {"build", "update"} and sys.version_info < MIN_PYTHON:
        _exocortex_python_ile_gec()
        print(
            "İçerik indeksi için Python "
            f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]} ya da üzeri gerekli; "
            f"bu yorumlayıcı {sys.version_info.major}."
            f"{sys.version_info.minor}.{sys.version_info.micro}. "
            "EXOCORTEX_PYTHON ile daha yeni bir yorumlayıcı gösterin "
            "(örn. EXOCORTEX_PYTHON=python3.14) ya da PATH'teki python3'ü "
            "yükseltin (kontrol: python3 --version).",
            file=sys.stderr,
        )
        return 2

    if args.command == "update" and not args.db.exists():
        print("İçerik indeksi bulunamadı; tam indeks kuruluyor.", file=sys.stderr)
        args.command = "build"
        args.max_docs = None

    if args.command == "build":
        icloud_root = args.icloud_root or default_icloud_root(args.home)
        try:
            with _exclusive_lock(args.db):
                stats = build(args.db, args.home, icloud_root, args.max_docs)
        except (OSError, IcerikError) as exc:
            print(f"İçerik indeksi kurulamadı: {exc}", file=sys.stderr)
            return 2
        print(
            "İçerik indeksi hazır: "
            f"{stats['row_count']} belge, "
            f"{stats['skipped_empty']} boş atlandı, "
            f"{stats['skipped_size']} büyük atlandı."
        )
        _secure_logs()
        return 0

    if args.command == "search":
        try:
            results = search(args.db, args.query, args.limit, dedup=not args.all)
        except (OSError, IcerikError) as exc:
            print(f"Arama başarısız: {exc}", file=sys.stderr)
            return 2
        if not results:
            print("Sonuç yok.")
            if not _query_tokens(args.query):
                print(
                    "İpucu: sorgudan çekirdek kelime çıkmadı; "
                    "farklı kelimeler deneyin.",
                    file=sys.stderr,
                )
            return 0
        _print_search(results)
        return 0

    if args.command == "update":
        icloud_root = args.icloud_root or default_icloud_root(args.home)
        try:
            with _exclusive_lock(args.db):
                stats = update(args.db, args.home, icloud_root)
        except (OSError, IcerikError) as exc:
            print(f"İçerik indeksi güncellenemedi: {exc}", file=sys.stderr)
            return 2
        print(
            "İçerik indeksi güncellendi: "
            f"{stats['added']} yeni, {stats['changed']} değişti, "
            f"{stats['removed']} kaldırıldı."
        )
        for source in stats["guarded_sources"]:
            print(
                f"UYARI: {source} taraması boş döndü; bu kaynağın "
                "kayıtları silinmedi.",
                file=sys.stderr,
            )
        if stats["removed_sample"]:
            print("Kaldırılan ilk kayıtlar:")
            for key in stats["removed_sample"]:
                print(f"  - {key}")
        _secure_logs()
        return 0

    parser.print_help(file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
