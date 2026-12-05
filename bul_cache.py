#!/usr/bin/env python3
"""Build and query a local, disposable metadata cache for ``bin/bul``."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unicodedata


SCHEMA_VERSION = 5
SUPPORTED_SCHEMA_VERSIONS = {1, 2, 3, SCHEMA_VERSION}
BATCH_SIZE = 10_000
HEADER_FORMATS = {
    "KAYNAK\tBOYUT_BAYT\tYOL": "YOL",
    "KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1": "YOL_ESCAPED_V1",
}


class CacheError(RuntimeError):
    """A cache cannot be safely built or used."""


def _signature(file_stat: os.stat_result) -> tuple[int, int, int, int]:
    return (
        file_stat.st_dev,
        file_stat.st_ino,
        file_stat.st_size,
        file_stat.st_mtime_ns,
    )


def _regular_file(path: Path) -> os.stat_result:
    try:
        file_stat = path.stat()
    except OSError as exc:
        raise CacheError(f"İndeks okunamadı: {exc}") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise CacheError("İndeks normal bir dosya değil.")
    return file_stat


def _reject_cache_source_alias(
    index: Path, cache: Path, index_stat: os.stat_result
) -> None:
    try:
        if index.resolve() == cache.resolve():
            raise CacheError("İndeks ve önbellek aynı dosya olamaz.")
        cache_stat = cache.stat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise CacheError(f"Önbellek yolu doğrulanamadı: {exc}") from exc

    if (index_stat.st_dev, index_stat.st_ino) == (
        cache_stat.st_dev,
        cache_stat.st_ino,
    ):
        raise CacheError("İndeks ve önbellek aynı dosya olamaz.")


def _hash_stable(path: Path) -> tuple[str, str]:
    before = _regular_file(path)
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            raw_header = stream.readline()
            digest.update(raw_header)
            header = _record_without_line_ending(raw_header).decode("utf-8")
            path_format = HEADER_FORMATS.get(header)
            if path_format is None:
                raise CacheError("İndeks TSV başlığı desteklenmiyor.")
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except UnicodeDecodeError as exc:
        raise CacheError("İndeks TSV başlığı UTF-8 değil.") from exc
    except OSError as exc:
        raise CacheError(f"İndeks özeti hesaplanamadı: {exc}") from exc
    after = _regular_file(path)
    if _signature(before) != _signature(after):
        raise CacheError("İndeks doğrulama sırasında değişti; önbellek kullanılmadı.")
    return digest.hexdigest(), path_format


def _record_without_line_ending(raw_line: bytes) -> bytes:
    if raw_line.endswith(b"\n"):
        raw_line = raw_line[:-1]
        if raw_line.endswith(b"\r"):
            raw_line = raw_line[:-1]
    return raw_line


def escape_path_bytes(path: str | os.PathLike[str]) -> bytes:
    """Encode one path using the index's visible control-character escapes."""
    escaped = bytearray()
    for byte in os.fsencode(path):
        if byte == 0x5C:
            escaped.extend(b"\\\\")
        elif byte == 0x09:
            escaped.extend(b"\\t")
        elif byte == 0x0A:
            escaped.extend(b"\\n")
        elif byte == 0x0D:
            escaped.extend(b"\\r")
        elif byte < 0x20 or byte == 0x7F:
            escaped.extend(("\\x%02x" % byte).encode("ascii"))
        else:
            escaped.append(byte)
    return bytes(escaped)


def build_cache(
    index_path: str | Path,
    cache_path: str | Path,
    index_metadata_path: str | Path | None = None,
) -> tuple[int, str]:
    """Build a cache and atomically replace the old cache.

    ``index_metadata_path`` lets a staged index record the canonical path it
    will occupy after publication. The staged file must be renamed into that
    path without changing its inode or metadata.
    """
    index = Path(index_path)
    cache = Path(cache_path)
    metadata_index = Path(index_metadata_path) if index_metadata_path else index
    initial_stat = _regular_file(index)
    _reject_cache_source_alias(index, cache, initial_stat)
    try:
        cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{cache.name}.", suffix=".building", dir=cache.parent
        )
        os.close(descriptor)
        os.chmod(temporary_name, 0o600)
    except OSError as exc:
        raise CacheError(f"Önbellek için geçici dosya açılamadı: {exc}") from exc

    temporary = Path(temporary_name)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(temporary)
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE directories ("
            "id INTEGER PRIMARY KEY, prefix TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE entries ("
            "id INTEGER PRIMARY KEY, source TEXT NOT NULL, "
            "size_text TEXT NOT NULL, directory_id INTEGER NOT NULL, "
            "basename TEXT NOT NULL)"
        )
        try:
            connection.execute(
                "CREATE VIRTUAL TABLE name_fts USING "
                "fts5(basename, tokenize='trigram', content='', "
                "columnsize=0, detail=none)"
            )
            connection.execute(
                "CREATE VIRTUAL TABLE directory_fts USING "
                "fts5(prefix, tokenize='trigram', content='', "
                "columnsize=0, detail=none)"
            )
        except sqlite3.OperationalError as exc:
            raise CacheError("Bu Python SQLite derlemesinde FTS5 trigram desteği yok.") from exc
        connection.execute(
            "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )

        digest = hashlib.sha256()
        entry_batch: list[tuple[int, str, str, int, str]] = []
        name_batch: list[tuple[int, str]] = []
        directory_batch: list[tuple[int, str]] = []
        directory_fts_batch: list[tuple[int, str]] = []
        directory_ids: dict[str, int] = {}
        next_directory_id = 1
        row_count = 0
        byte_count = 0
        try:
            with index.open("rb") as stream:
                raw_header = stream.readline()
                digest.update(raw_header)
                byte_count += len(raw_header)
                header = _record_without_line_ending(raw_header).decode("utf-8")
                if header not in HEADER_FORMATS:
                    raise CacheError("İndeks TSV başlığı desteklenmiyor.")

                for line_number, raw_line in enumerate(stream, start=2):
                    digest.update(raw_line)
                    byte_count += len(raw_line)
                    columns = _record_without_line_ending(raw_line).split(b"\t")
                    if len(columns) != 3:
                        raise CacheError(
                            f"İndeks satırı geçersiz: satır {line_number}, "
                            f"{len(columns)} sütun."
                        )
                    try:
                        source, size_text, path = (
                            column.decode("utf-8") for column in columns
                        )
                    except UnicodeDecodeError as exc:
                        raise CacheError(
                            f"İndeks UTF-8 değil: satır {line_number}."
                        ) from exc

                    row_id = line_number - 1
                    basename = path.rsplit("/", 1)[-1]
                    directory_prefix = (
                        path.rsplit("/", 1)[0] + "/" if "/" in path else ""
                    )
                    directory_id = directory_ids.get(directory_prefix)
                    if directory_id is None:
                        directory_id = next_directory_id
                        next_directory_id += 1
                        directory_ids[directory_prefix] = directory_id
                        directory_batch.append((directory_id, directory_prefix))
                        directory_fts_batch.append(
                            (directory_id, _fold(directory_prefix))
                        )
                    entry_batch.append(
                        (row_id, source, size_text, directory_id, basename)
                    )
                    name_batch.append((row_id, _fold(basename)))
                    row_count += 1
                    if len(entry_batch) >= BATCH_SIZE:
                        if directory_batch:
                            connection.executemany(
                                "INSERT INTO directories VALUES (?, ?)",
                                directory_batch,
                            )
                            connection.executemany(
                                "INSERT INTO directory_fts(rowid, prefix) "
                                "VALUES (?, ?)",
                                directory_fts_batch,
                            )
                            directory_batch.clear()
                            directory_fts_batch.clear()
                        connection.executemany(
                            "INSERT INTO entries VALUES (?, ?, ?, ?, ?)",
                            entry_batch,
                        )
                        connection.executemany(
                            "INSERT INTO name_fts(rowid, basename) "
                            "VALUES (?, ?)",
                            name_batch,
                        )
                        entry_batch.clear()
                        name_batch.clear()

                if not raw_header:
                    raise CacheError("İndeks boş.")
                if directory_batch:
                    connection.executemany(
                        "INSERT INTO directories VALUES (?, ?)", directory_batch
                    )
                    connection.executemany(
                        "INSERT INTO directory_fts(rowid, prefix) VALUES (?, ?)",
                        directory_fts_batch,
                    )
                if entry_batch:
                    connection.executemany(
                        "INSERT INTO entries VALUES (?, ?, ?, ?, ?)", entry_batch
                    )
                    connection.executemany(
                        "INSERT INTO name_fts(rowid, basename) VALUES (?, ?)",
                        name_batch,
                    )
        except (OSError, UnicodeDecodeError) as exc:
            raise CacheError(f"İndeks okunamadı: {exc}") from exc

        final_stat = _regular_file(index)
        if _signature(initial_stat) != _signature(final_stat):
            raise CacheError("İndeks oluşturma sırasında değişti; eski önbellek korundu.")
        if byte_count != final_stat.st_size:
            raise CacheError("İndeks boyutu doğrulanamadı; eski önbellek korundu.")

        metadata = {
            "schema_version": str(SCHEMA_VERSION),
            "index_path": str(metadata_index.resolve()),
            "source_hash": digest.hexdigest(),
            "source_dev": str(final_stat.st_dev),
            "source_inode": str(final_stat.st_ino),
            "source_size": str(final_stat.st_size),
            "source_mtime_ns": str(final_stat.st_mtime_ns),
            "row_count": str(row_count),
        }
        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items()
        )
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        connection.commit()
        connection.close()
        connection = None

        os.replace(temporary, cache)
        return row_count, metadata["source_hash"]
    except (OSError, sqlite3.Error, CacheError) as exc:
        if connection is not None:
            connection.rollback()
            connection.close()
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc, CacheError):
            raise
        raise CacheError(f"Önbellek oluşturulamadı: {exc}") from exc


def _open_verified(
    index: Path, cache: Path
) -> tuple[sqlite3.Connection, str, int]:
    if not cache.is_file():
        raise CacheError("Önbellek yok; önce bul --cache-build çalıştırın.")
    try:
        uri = cache.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in SUPPORTED_SCHEMA_VERSIONS:
            raise CacheError("Önbellek sürümü desteklenmiyor; yeniden oluşturun.")
        metadata = dict(connection.execute("SELECT key, value FROM metadata"))
    except (OSError, sqlite3.Error, ValueError, CacheError) as exc:
        if "connection" in locals():
            connection.close()
        if isinstance(exc, CacheError):
            raise
        raise CacheError(f"Önbellek okunamadı: {exc}") from exc

    current_stat = _regular_file(index)
    expected = {
        "index_path": str(index.resolve()),
        "source_dev": str(current_stat.st_dev),
        "source_inode": str(current_stat.st_ino),
        "source_size": str(current_stat.st_size),
        "source_mtime_ns": str(current_stat.st_mtime_ns),
    }
    if any(metadata.get(key) != value for key, value in expected.items()):
        connection.close()
        raise CacheError("Önbellek eski; yenilemek için bul --cache-build çalıştırın.")

    try:
        current_hash, path_format = _hash_stable(index)
    except CacheError:
        connection.close()
        raise
    if metadata.get("source_hash") != current_hash:
        connection.close()
        raise CacheError("İndeks özeti değişti; eski önbellek kullanılmadı.")
    return connection, path_format, version


def _query_cache(
    index_path: str | Path,
    cache_path: str | Path,
    query_v1: str,
    parameters_v1: tuple[object, ...],
    query_v2: str,
    parameters_v2: tuple[object, ...],
) -> list[tuple[str, str, str, str]]:
    connection, path_format, version = _open_verified(
        Path(index_path), Path(cache_path)
    )
    try:
        query, parameters = (
            (query_v1, parameters_v1) if version == 1 else (query_v2, parameters_v2)
        )
        rows = connection.execute(query, parameters).fetchall()
        return [
            (str(source), str(size_text), str(path), path_format)
            for source, size_text, path in rows
        ]
    except sqlite3.Error as exc:
        raise CacheError(f"Önbellek sorgulanamadı: {exc}") from exc
    finally:
        connection.close()


def _fold(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = text.replace("ı", "i")
    text = text.replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _trigram_match_expression(term: str) -> str:
    trigrams = list(dict.fromkeys(term[index : index + 3] for index in range(len(term) - 2)))
    return " AND ".join('"' + trigram.replace('"', '""') + '"' for trigram in trigrams)


def _interleave_source_results(
    source_order: list[str],
    results_by_source: dict[str, list[tuple[str, str, str, str]]],
    limit: int,
) -> list[tuple[str, str, str, str]]:
    results: list[tuple[str, str, str, str]] = []
    offsets = {source: 0 for source in source_order}

    while len(results) < limit:
        added_result = False
        for source in source_order:
            rows = results_by_source.get(source, [])
            offset = offsets[source]
            if offset >= len(rows):
                continue
            results.append(rows[offset])
            offsets[source] += 1
            added_result = True
            if len(results) == limit:
                return results
        if not added_result:
            break

    return results


def search_index(
    index_path: str | Path, term: str, limit: int = 60
) -> list[tuple[str, str, str, str]]:
    """Search complete relative paths directly in the TSV index."""
    if not term:
        return []
    if limit < 1:
        raise CacheError("Sonuç sınırı en az 1 olmalı.")

    index = Path(index_path)
    needle = _fold(term)
    if not needle.strip():
        return []
    source_order: list[str] = []
    results_by_source: dict[str, list[tuple[str, str, str, str]]] = {}
    try:
        with index.open("rb") as stream:
            raw_header = stream.readline()
            if not raw_header:
                raise CacheError("İndeks boş.")
            try:
                header = _record_without_line_ending(raw_header).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise CacheError("İndeks TSV başlığı UTF-8 değil.") from exc
            path_format = HEADER_FORMATS.get(header)
            if path_format is None:
                raise CacheError("İndeks TSV başlığı desteklenmiyor.")

            for line_number, raw_line in enumerate(stream, start=2):
                columns = _record_without_line_ending(raw_line).split(b"\t")
                if len(columns) != 3:
                    raise CacheError(
                        f"İndeks satırı geçersiz: satır {line_number}, "
                        f"{len(columns)} sütun."
                    )
                try:
                    source, size_text, path = (
                        column.decode("utf-8") for column in columns
                    )
                except UnicodeDecodeError as exc:
                    raise CacheError(
                        f"İndeks UTF-8 değil: satır {line_number}."
                    ) from exc

                if needle not in _fold(path):
                    continue
                if source not in results_by_source:
                    source_order.append(source)
                    results_by_source[source] = []
                rows = results_by_source[source]
                if len(rows) < limit:
                    rows.append((source, size_text, path, path_format))
    except OSError as exc:
        raise CacheError(f"İndeks okunamadı: {exc}") from exc

    return _interleave_source_results(source_order, results_by_source, limit)


def search_cache(
    index_path: str | Path, cache_path: str | Path, term: str, limit: int = 60
) -> list[tuple[str, str, str, str]]:
    """Search complete relative paths, interleaving results by source."""
    if not term:
        return []
    if limit < 1:
        raise CacheError("Sonuç sınırı en az 1 olmalı.")

    connection, path_format, version = _open_verified(
        Path(index_path), Path(cache_path)
    )
    try:
        source_order = [
            str(row[0])
            for row in connection.execute(
                "SELECT source FROM entries GROUP BY source ORDER BY MIN(id)"
            )
        ]
        results_by_source: dict[str, list[tuple[str, str, str, str]]] = {}
        first_match_id: dict[str, int] = {}
        needle = _fold(term)
        if not needle.strip():
            return []
        connection.create_function("fold", 1, _fold)

        if version == 1:
            query = (
                "SELECT id, source, size_text, path FROM entries "
                "WHERE source = ? AND instr(fold(path), ?) > 0 "
                "ORDER BY id LIMIT ?"
            )
        else:
            query = (
                "SELECT e.id, e.source, e.size_text, d.prefix || e.basename "
                "FROM entries AS e JOIN directories AS d ON d.id = e.directory_id "
                "WHERE e.source = ? "
                "AND instr(fold(d.prefix || e.basename), ?) > 0 "
                "ORDER BY e.id LIMIT ?"
            )

        for source in source_order:
            rows_for_source: list[tuple[str, str, str, str]] = []
            if version >= 4 and len(needle) >= 3:
                candidates = connection.execute(
                    "WITH candidate_ids(id) AS ("
                    "SELECT rowid FROM name_fts WHERE name_fts MATCH ? "
                    "UNION "
                    "SELECT e2.id FROM entries AS e2 "
                    "WHERE e2.directory_id IN ("
                    "SELECT rowid FROM directory_fts "
                    "WHERE directory_fts MATCH ?)"
                    ") "
                    "SELECT e.id, e.source, e.size_text, d.prefix || e.basename "
                    "FROM candidate_ids AS c "
                    "JOIN entries AS e ON e.id = c.id "
                    "JOIN directories AS d ON d.id = e.directory_id "
                    "WHERE e.source = ? ORDER BY e.id",
                    (
                        _trigram_match_expression(needle),
                        _trigram_match_expression(needle),
                        source,
                    ),
                )
                for entry_id, row_source, size_text, path in candidates:
                    if needle not in _fold(str(path)):
                        continue
                    if source not in first_match_id:
                        first_match_id[source] = int(entry_id)
                    rows_for_source.append(
                        (str(row_source), str(size_text), str(path), path_format)
                    )
                    if len(rows_for_source) == limit:
                        break
            else:
                for entry_id, row_source, size_text, path in connection.execute(
                    query, (source, needle, limit)
                ):
                    if source not in first_match_id:
                        first_match_id[source] = int(entry_id)
                    rows_for_source.append(
                        (str(row_source), str(size_text), str(path), path_format)
                    )

            if rows_for_source:
                results_by_source[source] = rows_for_source

        matched_source_order = sorted(
            results_by_source, key=first_match_id.__getitem__
        )
        return _interleave_source_results(
            matched_source_order, results_by_source, limit
        )
    except sqlite3.Error as exc:
        raise CacheError(f"Önbellek sorgulanamadı: {exc}") from exc
    finally:
        connection.close()


def largest_cache(
    index_path: str | Path, cache_path: str | Path, limit: int = 20
) -> list[tuple[str, str, str, str]]:
    """Return the largest files in the legacy reverse-sort order."""
    if limit < 0:
        raise CacheError("Sonuç sınırı negatif olamaz.")
    query_v1 = (
        "SELECT source, size_text, path FROM entries "
        "ORDER BY CAST(size_text AS INTEGER) DESC, source DESC, "
        "size_text DESC, path DESC LIMIT ?"
    )
    query_v2 = (
        "SELECT e.source, e.size_text, d.prefix || e.basename "
        "FROM entries AS e JOIN directories AS d ON d.id = e.directory_id "
        "ORDER BY CAST(e.size_text AS INTEGER) DESC, e.source DESC, "
        "e.size_text DESC, (d.prefix || e.basename) DESC LIMIT ?"
    )
    parameters = (limit,)
    return _query_cache(
        index_path, cache_path, query_v1, parameters, query_v2, parameters
    )


def extension_cache(
    index_path: str | Path,
    cache_path: str | Path,
    extension: str,
    limit: int = 50,
) -> list[tuple[str, str, str, str]]:
    """Return paths ending in the requested extension, largest first."""
    suffix = "." + extension.lower()
    query_v1 = (
        "SELECT source, size_text, path FROM entries "
        "WHERE length(path) >= length(?) "
        "AND lower(substr(path, -length(?))) = ? "
        "ORDER BY CAST(size_text AS INTEGER) DESC, source ASC, "
        "size_text ASC, path ASC LIMIT ?"
    )
    query_v2 = (
        "SELECT e.source, e.size_text, d.prefix || e.basename "
        "FROM entries AS e JOIN directories AS d ON d.id = e.directory_id "
        "WHERE length(d.prefix || e.basename) >= length(?) "
        "AND lower(substr(d.prefix || e.basename, -length(?))) = ? "
        "ORDER BY CAST(e.size_text AS INTEGER) DESC, e.source ASC, "
        "e.size_text ASC, (d.prefix || e.basename) ASC LIMIT ?"
    )
    parameters = (suffix, suffix, suffix, limit)
    return _query_cache(
        index_path, cache_path, query_v1, parameters, query_v2, parameters
    )


def main(arguments: list[str]) -> int:
    if arguments and arguments[0] == "escape-path" and len(arguments) >= 2:
        for index, path in enumerate(arguments[1:]):
            if index:
                sys.stdout.buffer.write(b"\n")
            sys.stdout.buffer.write(escape_path_bytes(path))
        return 0

    if len(arguments) in (3, 4) and arguments[0] == "build":
        try:
            metadata_index_path = arguments[3] if len(arguments) == 4 else None
            rows, _ = build_cache(
                arguments[1], arguments[2], metadata_index_path
            )
        except CacheError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"Önbellek hazır: {rows} kayıt.")
        return 0

    if len(arguments) == 4 and arguments[0] == "search-index":
        try:
            rows = search_index(arguments[1], arguments[2], int(arguments[3]))
        except (CacheError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for row in rows:
            print("\t".join(row))
        return 0

    if len(arguments) == 5 and arguments[0] == "search":
        try:
            rows = search_cache(
                arguments[1], arguments[2], arguments[3], int(arguments[4])
            )
        except (CacheError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for row in rows:
            print("\t".join(row))
        return 0

    if len(arguments) == 4 and arguments[0] == "largest":
        try:
            rows = largest_cache(arguments[1], arguments[2], int(arguments[3]))
        except (CacheError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for row in rows:
            print("\t".join(row))
        return 0

    if len(arguments) == 5 and arguments[0] == "extension":
        try:
            rows = extension_cache(
                arguments[1], arguments[2], arguments[3], int(arguments[4])
            )
        except (CacheError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for row in rows:
            print("\t".join(row))
        return 0

    print(
        "Kullanım: bul_cache.py escape-path <yol> [<yol> ...] | "
        "build <indeks> <önbellek> [<yayımlanacak-indeks-yolu>] | "
        "search-index <indeks> <terim> <sınır> | "
        "search <indeks> <önbellek> <terim> <sınır> | "
        "largest <indeks> <önbellek> <sınır> | "
        "extension <indeks> <önbellek> <uzantı> <sınır>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
