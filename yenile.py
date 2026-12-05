#!/usr/bin/env python3
"""Refresh Exocortex's path-only index and matching SQLite cache."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import syslog
import tempfile
import time

import bul_cache


HEADER = b"KAYNAK\tBOYUT_BAYT\tYOL_ESCAPED_V1\n"
REFRESH_MARKER_NAME = ".yenile-suruyor"
LOCK_NAME = ".yenile.lock"
SOURCES = ("MAC", "ICLOUD", "APPS")

_STALE_SHA_RE = re.compile(r"SHA-256:\s*`([0-9a-fA-F]{64})`")


def _env_path(name: str, default: Path) -> Path:
    """Ortam değişkeniyle geçersiz kılınabilen yol."""
    value = os.environ.get(name)
    if value:
        return Path(value).expanduser()
    return default


def exocortex_root(home: Path) -> Path:
    """İndeks kökü: EXOCORTEX_ROOT, yoksa <home>/Exocortex."""
    return _env_path("EXOCORTEX_ROOT", home / "Exocortex")


def exocortex_cache(home: Path) -> Path:
    """Önbellek dizini: EXOCORTEX_CACHE, yoksa <home>/Library/Caches/Exocortex."""
    return _env_path(
        "EXOCORTEX_CACHE", home / "Library" / "Caches" / "Exocortex"
    )


def exocortex_logs(home: Path) -> Path:
    """Günlük dizini: EXOCORTEX_LOGS, yoksa <home>/Library/Logs/Exocortex."""
    return _env_path(
        "EXOCORTEX_LOGS", home / "Library" / "Logs" / "Exocortex"
    )


def default_icloud_root(home: Path) -> Path:
    """iCloud kökü: EXOCORTEX_ICLOUD, yoksa ~/Library/Mobile Documents/com~apple~CloudDocs."""
    return _env_path(
        "EXOCORTEX_ICLOUD",
        home / "Library" / "Mobile Documents" / "com~apple~CloudDocs",
    )


class RefreshError(RuntimeError):
    """A complete, verifiable index generation could not be prepared."""


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path.expanduser())))


def _is_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False


def _is_generated_temporary(
    path: Path, index_path: Path, cache_path: Path
) -> bool:
    name = path.name
    return any(
        name.startswith(f".{target.name}.") and name.endswith(".building")
        for target in (index_path, cache_path)
    )


def _walk_source(
    source: str,
    root: Path,
    base: Path,
    excluded_roots: tuple[Path, ...],
    excluded_files: tuple[Path, ...],
    index_path: Path,
    cache_path: Path,
):
    try:
        root_stat = root.stat(follow_symlinks=False)
    except OSError as exc:
        raise RefreshError(
            f"{source} kaynağı erişilemiyor ({type(exc).__name__})."
        ) from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise RefreshError(f"{source} kaynağı bir klasör değil.")

    def fail_walk(_error: OSError) -> None:
        raise RefreshError(f"{source} kaynağı tam taranamadı.")

    try:
        for current, directory_names, file_names in os.walk(
            root,
            topdown=True,
            onerror=fail_walk,
            followlinks=False,
        ):
            current_path = Path(current)
            kept_directories: list[str] = []
            for name in directory_names:
                directory = current_path / name
                if directory.is_symlink():
                    continue
                if any(_is_within(directory, excluded) for excluded in excluded_roots):
                    continue
                if _is_generated_temporary(directory, index_path, cache_path):
                    continue
                kept_directories.append(name)
            directory_names[:] = sorted(kept_directories)

            for name in sorted(file_names):
                path = current_path / name
                if any(path == excluded for excluded in excluded_files):
                    continue
                if _is_generated_temporary(path, index_path, cache_path):
                    continue
                try:
                    file_stat = path.stat(follow_symlinks=False)
                except OSError as exc:
                    raise RefreshError(
                        f"{source} kaynağı tam taranamadı ({type(exc).__name__})."
                    ) from exc
                if not stat.S_ISREG(file_stat.st_mode):
                    continue
                try:
                    relative_path = path.relative_to(base).as_posix()
                except ValueError as exc:
                    raise RefreshError(
                        f"{source} yol kapsamı doğrulanamadı."
                    ) from exc
                yield file_stat.st_size, bul_cache.escape_path_bytes(
                    "./" + relative_path
                )
    except OSError as exc:
        raise RefreshError(
            f"{source} kaynağı tam taranamadı ({type(exc).__name__})."
        ) from exc


def _write_staged_index(
    staged_index: Path,
    home: Path,
    icloud_root: Path,
    apps_root: Path,
    live_index: Path,
    live_cache: Path,
    marker: Path,
    lock: Path,
) -> dict[str, int]:
    roots = (
        (
            "MAC",
            home,
            home,
            (
                icloud_root,
                home / "Library",
                exocortex_root(home) / "00-INDEKS",
            ),
        ),
        ("ICLOUD", icloud_root, icloud_root, ()),
        ("APPS", apps_root, apps_root, ()),
    )
    excluded_files = (staged_index, live_index, live_cache, marker, lock)
    counts: dict[str, int] = {}

    try:
        with staged_index.open("wb") as output:
            os.chmod(staged_index, 0o600)
            output.write(HEADER)
            for source, root, base, excluded_roots in roots:
                count = 0
                for size, escaped_path in _walk_source(
                    source,
                    root,
                    base,
                    excluded_roots,
                    excluded_files,
                    live_index,
                    live_cache,
                ):
                    output.write(
                        source.encode("ascii")
                        + b"\t"
                        + str(size).encode("ascii")
                        + b"\t"
                        + escaped_path
                        + b"\n"
                    )
                    count += 1
                if count == 0:
                    raise RefreshError(f"{source} kaynağında dosya bulunamadı.")
                counts[source] = count
            output.flush()
            os.fsync(output.fileno())
    except OSError as exc:
        raise RefreshError(
            f"Yeni indeks geçici dosyaya yazılamadı ({type(exc).__name__})."
        ) from exc

    return counts


def _new_cache_stage(cache_path: Path) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".{cache_path.name}.",
        suffix=".building",
        dir=cache_path.parent,
    )
    os.close(descriptor)
    os.unlink(name)
    return Path(name)


def _verify_staged_cache(
    cache_stage: Path,
    staged_index: Path,
    live_index: Path,
    expected_rows: int,
) -> None:
    try:
        connection = sqlite3.connect(
            cache_stage.resolve().as_uri() + "?mode=ro", uri=True
        )
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            metadata = dict(
                connection.execute("SELECT key, value FROM metadata")
            )
            version = connection.execute("PRAGMA user_version").fetchone()[0]
        finally:
            connection.close()
        source_hash, _ = bul_cache._hash_stable(staged_index)
    except (OSError, sqlite3.Error, bul_cache.CacheError, ValueError) as exc:
        raise RefreshError("Yeni önbellek doğrulanamadı.") from exc

    if (
        integrity != "ok"
        or version != bul_cache.SCHEMA_VERSION
        or metadata.get("index_path") != str(live_index.resolve())
        or metadata.get("source_hash") != source_hash
        or metadata.get("row_count") != str(expected_rows)
    ):
        raise RefreshError("Yeni indeks ve önbellek eşleşmiyor.")


def _cache_matches_index(index_path: Path, cache_path: Path) -> bool:
    try:
        connection, _, _ = bul_cache._open_verified(index_path, cache_path)
    except bul_cache.CacheError:
        return False
    connection.close()
    return True


def _stamp_map_snapshot(index_path: Path, counts: dict[str, int]) -> None:
    snapshot = index_path.parent / "AGAC_HARITASI.md"
    try:
        if not snapshot.is_file() or snapshot.is_symlink():
            return
    except OSError:
        return
    try:
        digest = hashlib.sha256()
        with index_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        size = index_path.stat(follow_symlinks=False).st_size
    except OSError as exc:
        print(f"UYARI: künye okunamadı ({type(exc).__name__}).", file=sys.stderr)
        return
    fingerprint = digest.hexdigest()
    stamp = (
        f"> CANLI KÜNYE (otomatik): {time.strftime('%Y-%m-%d %H:%M')} · "
        f"{sum(counts.values())} veri satırı · {size} bayt · "
        f"SHA-256: `{fingerprint}` · "
        + " · ".join(f"{source} {counts.get(source, 0)}" for source in SOURCES)
        + "\n"
    )
    try:
        descriptor = os.open(
            snapshot, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        )
    except OSError as exc:
        print(f"UYARI: künye damgası açılamadı ({type(exc).__name__}).", file=sys.stderr)
        return
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            text = handle.read()
    except (OSError, ValueError) as exc:
        print(f"UYARI: künye damgası okunamadı ({type(exc).__name__}).", file=sys.stderr)
        return
    lines = text.splitlines(keepends=True)
    stamp_position = None
    for position, line in enumerate(lines):
        if line.startswith("> CANLI KÜNYE"):
            lines[position] = stamp
            stamp_position = position
            break
    else:
        anchor = 1 if lines and lines[0].startswith("# AĞAÇ HARİTASI") else 0
        lines.insert(anchor, stamp)
        stamp_position = anchor
    warning = (
        "> UYARI (otomatik): gövde künyesi bayat — "
        "güncel künye yukarıdaki CANLI KÜNYE satırındadır.\n"
    )
    if not any(line.startswith("> UYARI (otomatik)") for line in lines):
        stale = any(
            match.group(1).lower() != fingerprint
            for line in lines
            if not line.startswith("> CANLI KÜNYE")
            for match in [_STALE_SHA_RE.search(line)]
            if match is not None
        )
        if stale:
            lines.insert(stamp_position + 1, warning)
    staged = None
    try:
        descriptor, staged = tempfile.mkstemp(
            prefix=".AGAC_HARITASI.",
            suffix=".stamping",
            dir=snapshot.parent,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write("".join(lines))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staged, 0o600)
        os.replace(staged, snapshot)
        staged = None
    except (OSError, ValueError) as exc:
        print(f"UYARI: künye damgası yazılamadı ({type(exc).__name__}).", file=sys.stderr)
    finally:
        if staged is not None:
            try:
                os.unlink(staged)
            except OSError:
                pass


def _write_refresh_marker(marker: Path) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(marker, flags, 0o600)
    try:
        os.write(descriptor, b"refresh in progress\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _secure_outputs(home: Path) -> None:
    logs = exocortex_logs(home)
    try:
        candidates = list(logs.glob("*.log"))
    except OSError:
        candidates = []
    for log in candidates:
        try:
            if log.is_file() and not log.is_symlink():
                os.chmod(log, 0o600)
        except OSError:
            continue
    for directory in (
        exocortex_root(home) / "00-INDEKS",
        exocortex_cache(home),
    ):
        try:
            if directory.is_dir() and not directory.is_symlink():
                os.chmod(directory, 0o700)
        except OSError:
            continue


def refresh(
    home: Path,
    icloud_root: Path,
    apps_root: Path,
) -> dict[str, int] | None:
    home = _absolute(home)
    icloud_root = _absolute(icloud_root)
    apps_root = _absolute(apps_root)
    index_path = exocortex_root(home) / "00-INDEKS" / "dosya_indeksi.tsv"
    cache_path = exocortex_cache(home) / "dosya_indeksi.sqlite3"
    marker = index_path.parent / REFRESH_MARKER_NAME
    lock = cache_path.parent / LOCK_NAME

    index_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _secure_outputs(home)
    lock_fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    os.fchmod(lock_fd, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None

        if marker.exists() and _cache_matches_index(index_path, cache_path):
            marker.unlink()

        descriptor, staged_name = tempfile.mkstemp(
            prefix=f".{index_path.name}.",
            suffix=".building",
            dir=index_path.parent,
        )
        os.fchmod(descriptor, 0o600)
        os.close(descriptor)
        staged_index = Path(staged_name)
        cache_stage: Path | None = None
        try:
            counts = _write_staged_index(
                staged_index,
                home,
                icloud_root,
                apps_root,
                index_path,
                cache_path,
                marker,
                lock,
            )
            total_rows = sum(counts.values())
            cache_stage = _new_cache_stage(cache_path)
            cache_tool = Path(__file__).with_name("bul_cache.py")
            built = subprocess.run(
                [
                    sys.executable,
                    str(cache_tool),
                    "build",
                    str(staged_index),
                    str(cache_stage),
                    str(index_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if built.returncode != 0:
                raise RefreshError("Yeni önbellek oluşturulamadı.")
            _verify_staged_cache(
                cache_stage, staged_index, index_path, total_rows
            )

            _write_refresh_marker(marker)
            os.replace(staged_index, index_path)
            staged_index = None
            os.replace(cache_stage, cache_path)
            cache_stage = None
            _stamp_map_snapshot(index_path, counts)
            marker.unlink(missing_ok=True)
            return counts
        finally:
            if staged_index is not None:
                staged_index.unlink(missing_ok=True)
            if cache_stage is not None:
                cache_stage.unlink(missing_ok=True)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Yalnızca dosya yolu ve boyutlarından Exocortex indeksi yeniler."
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("EXOCORTEX_HOME") or Path.home()),
    )
    parser.add_argument(
        "--icloud-root",
        type=Path,
        help="iCloud kökü (varsayılan: EXOCORTEX_ICLOUD ya da ~/Library/Mobile Documents/com~apple~CloudDocs)",
    )
    parser.add_argument(
        "--apps-root",
        type=Path,
        default=Path(os.environ.get("EXOCORTEX_APPS") or "/Applications"),
        help="Uygulama kökü (varsayılan: EXOCORTEX_APPS ya da /Applications)",
    )
    parser.add_argument("--launchd", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def _report(message: str, *, error: bool, launchd: bool) -> None:
    if launchd:
        priority = syslog.LOG_ERR if error else syslog.LOG_NOTICE
        try:
            syslog.syslog(priority, f"exocortex-index-refresh: {message}")
            return
        except OSError:
            pass
    print(message, file=sys.stderr if error else sys.stdout)


def main() -> int:
    arguments = _arguments()
    home = _absolute(arguments.home)
    icloud_root = arguments.icloud_root or default_icloud_root(home)
    try:
        counts = refresh(home, icloud_root, arguments.apps_root)
    except (OSError, RefreshError) as exc:
        message = str(exc) if isinstance(exc, RefreshError) else (
            f"Yenileme dosya işlemi başarısız ({type(exc).__name__})."
        )
        _report(
            f"Yenileme tamamlanmadı: {message}",
            error=True,
            launchd=arguments.launchd,
        )
        return 2

    if counts is None:
        _report(
            "Yenileme atlandı; başka bir yenileme çalışıyor.",
            error=False,
            launchd=arguments.launchd,
        )
        return 0
    _report(
        "İndeks yenilendi: "
        + ", ".join(f"{source}={counts[source]}" for source in SOURCES),
        error=False,
        launchd=arguments.launchd,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
