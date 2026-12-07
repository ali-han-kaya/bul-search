# `bul` — a local file search stack that works when Spotlight doesn't

A small, dependency-free search stack for macOS built around a single idea:
**keep your own index**. It searches file names and file contents from a
SQLite cache it builds itself, so it keeps working when Spotlight indexing is
broken, rebuilding, or simply wrong.

Written in pure Python 3 + zsh. No third-party packages. Everything lives in
`~`.

> Code comments and docstrings are in Turkish (the author's working language).
> This README is in English so the tool is usable outside that context.

---

## What is in here

| File | Role |
|---|---|
| `bul` | The command you type. Dispatches to the index cache or to a plain grep fallback. |
| `bul_paths.zsh` | Decodes the index path format (`YOL_ESCAPED_V1`) and expands it back to a real path. |
| `bul_cache.py` | Builds and queries the SQLite cache; also builds the index directly. |
| `yenile.py` | Refreshes the path index and its cache (full build, atomic swap). |
| `icerik.py` | Content index: extracts text from PDF/DOCX/HTML/RTF/plain text into SQLite and searches it. |
| `saglik` | Read-only health report: index sizes, scheduled jobs, disk, logs. |
| `test_*.py` | 148 tests, standard library `unittest` only. |
| `_test_destek.py` | Shared test precondition: below Python 3.11 the suite stops with one version line instead of tracebacks. Named with a leading underscore so `pytest` does not collect it as a test module. |
| `_kesif_tarama.py` | The discovery scanner: finds files that carry tests the collector cannot see. Split out of `test_saglik.py` so the test file holds tests only. Same leading underscore, for the same reason. |

### Commands

```
bul <word>              file names containing <word>
bul -i <word>           file contents containing <word>  (content index; grep fallback)
bul -b <N>              the N largest files in the index
bul -t <ext>            files with a given extension
bul --cache-build       build/refresh the SQLite cache from the TSV index
bul --escape-path <p>   escape a path for the TSV `YOL` column
```

```
python3 yenile.py                 # refresh path index + cache
python3 icerik.py build  DB       # build content index
python3 icerik.py update DB       # incremental update
python3 icerik.py search DB WORD 40
./saglik                          # health report, changes nothing
```

---

## How it works

1. **Path index** — a TSV file, one line per file: `SOURCE<TAB>BYTES<TAB>ESCAPED_PATH`.
   Paths are stored relative (`./Documents/x.pdf`); the source column
   (`MAC`, `ICLOUD`, `APPS`) tells the reader which root to prepend. Control
   characters in paths are escaped (`\t`, `\n`, `\xHH`), so a path containing a
   newline or a tab cannot corrupt the index.
2. **Cache** — the same index loaded into SQLite for fast lookups by name,
   size, or extension. Rebuilt only when the index signature changes.
3. **Content index** — text is extracted from supported documents into SQLite
   and searched. If the content index is missing, `bul -i` falls back to a
   bounded `grep` over a few directories instead of failing.

The index is disposable. Deleting it costs one rebuild, never data.

---

## Install

```sh
git clone <this repo> ~/bin/bul
chmod +x ~/bin/bul/bul ~/bin/bul/saglik
export PATH="$HOME/bin/bul:$PATH"        # add to ~/.zshrc to keep it
```

Then build the first index:

```sh
EXOCORTEX_HOME="$HOME" python3 ~/bin/bul/yenile.py
```

Requirements:

- macOS — measured on macOS 27.2. `saglik` uses `launchctl`, `yenile.py` uses
  `syslog`, `bul_cache.py` uses `fcntl`. The search path itself is portable;
  Linux was not tried.
- Python 3.11 or newer — measured on 3.11.15 and 3.14.6. This is a requirement
  on the interpreter `PATH` resolves as **`python3`**, not on whichever one you
  use to start a script: `bul` shells out to `python3` for every cache lookup
  and for the content search, and the tests spawn it too. Check it with
  `python3 --version`; if your shell has 3.9 (macOS's stock one) and the good
  interpreter lives elsewhere, put it first on `PATH`, or set
  `EXOCORTEX_PYTHON` to it — `bul` calls that interpreter, and `icerik.py`
  re-executes itself into it.
  Below 3.10, `python3 icerik.py build` and `update` stop with an explicit
  version message and exit `2` instead of a traceback —
  `Path.stat(follow_symlinks=...)` needs 3.10. (Below 3.13, `Path.is_file()`
  raises `PermissionError` on unreadable directories; the code handles both
  behaviours explicitly, see `_is_file_quietly` in `icerik.py`.)
- `zsh`, `sqlite3` (both ship with macOS).
- Optional: `pdftotext` (poppler) for PDF content extraction. Without it, PDFs
  are skipped, not fatal.

---

## Configuration

Every path is overridable. Nothing is hardcoded to a particular user.

| Variable | Default | Used by |
|---|---|---|
| `EXOCORTEX_HOME` | `$HOME` | root that `MAC` source paths expand into |
| `EXOCORTEX_ROOT` | `$HOME/Exocortex` | where the TSV index lives |
| `EXOCORTEX_CACHE` | `$HOME/Library/Caches/Exocortex` | SQLite caches |
| `EXOCORTEX_LOGS` | `$HOME/Library/Logs/Exocortex` | log directory |
| `EXOCORTEX_ICLOUD` | `$HOME/Library/Mobile Documents/com~apple~CloudDocs` | iCloud root |
| `EXOCORTEX_APPS` | `/Applications` | root that `APPS` source paths expand into |
| `EXOCORTEX_FALLBACK_DIRS` | `~/Desktop:~/Documents` | colon-separated dirs for the grep fallback |
| `EXOCORTEX_PYTHON` | `python3` | interpreter `bul` calls for `bul_cache.py` and `icerik.py` |

Example: index only a scratch tree, with no iCloud and no `/Applications`:

```sh
export EXOCORTEX_HOME="$HOME/testhome"
export EXOCORTEX_ROOT="$HOME/testhome"
export EXOCORTEX_CACHE="$HOME/testhome/cache"
export EXOCORTEX_ICLOUD="$HOME/testhome/icloud"
export EXOCORTEX_APPS="$HOME/testhome/apps"
python3 yenile.py
bul report
```

`EXOCORTEX_ROOT` is the **root**, not the index folder: the index is written to
`$EXOCORTEX_ROOT/00-INDEKS/dosya_indeksi.tsv`.

**A source must contain at least one file.** `yenile.py` refuses to write an
index when a declared source (`MAC`, `ICLOUD`, `APPS`) turns up empty — it
exits `2` with `... kaynağında dosya bulunamadı`. This is the tool telling you
a path is probably wrong. In the example above, put one file under `icloud/`
and one under `apps/` before running it, or point `EXOCORTEX_ICLOUD` and
`EXOCORTEX_APPS` at directories that already have content.

---

## Tests

```sh
for t in test_bul_cache.py test_icerik.py test_yenile.py test_saglik.py \
         test_surum_kapisi.py; do
  python3 "$t"
done
```

148 tests, no network, no third-party packages. Tests that need this machine's
personal setup (launchd jobs, the author's `~/.config/opencode` command files)
skip themselves when those are absent.

Measured with Python 3.14.6: `Ran=56/63/8/18/3`, every file exits `0` and every
one reports `OK` with no skips. `pytest -q` gives `148 passed`, and
`python3 -m unittest discover` gives `OK`. That measurement assumes `python3` on
`PATH` is the same 3.11+ interpreter, because the tests spawn `python3` rather
than reusing the interpreter that runs them. (An earlier revision of this file
claimed the same numbers for 3.11.15; those were measured before the tests added
in `9cca335`, and have not been re-measured since.)

**Below 3.11, the suite refuses to run and says so.** Each test module calls
`_test_destek.surum_kapisi()` after its imports; below 3.11 that prints one
line naming the required version and exits `0` — not 40+ tracebacks:

```
$ python3 test_icerik.py
Bu testler Python 3.11 ya da uzeri ister; bu yorumlayici 3.9. ...
```

3.11 is the highest of two requirements, and both are real: `icerik.py` needs
3.10 (`Path.stat(follow_symlinks=...)`), and 39 of the tests run `bul` as a
subprocess, which refuses anything under 3.11. A gate at 3.10 would let those
39 run and fail on the version check — `_test_destek.py` therefore pins 3.11,
and `test_surum_kapisi.py` fails if the gate is ever set below what `bul` or
`icerik.py` demand.

The same guard makes `pytest` report `5 skipped` and
`python3 -m unittest discover` report `OK (skipped=5)`. `python3 -m unittest
test_icerik` (one module, no discovery) still prints a `SkipTest` traceback —
unittest catches that only during discovery. Use the loop above or `discover`.

### Continuous integration

`.github/workflows/tests.yml` runs on every push to `main` and every pull
request. Two jobs, because the suite is meant to behave two ways:

| Job | Python | What it proves |
|---|---|---|
| `suite` | 3.11, 3.12, 3.13 | Full suite passes (`OK`, no failures) |
| `gate` | 3.9 | Every module prints its one version line, exits `0`, no tracebacks |

Both run on `macos-latest`: `saglik` is `zsh` with `#!/bin/zsh`, and it uses
`stat -f` (BSD) and `launchctl`. A Linux runner would not exercise the real code.

The `suite` job sets `HOME` to a throwaway directory so the run matches a fresh
machine. On a clean machine exactly **7** tests skip — 5 command-file guards,
1 launchd/log guard, 1 live-index guard — and the job **fails if the count
moves**. Without that check, a test could start skipping silently and the suite
would stay green, which is the failure mode this repository has already hit once.

`OK` alone is not a sufficient gate, because a smaller suite is still an `OK`
suite. Two further checks close that:

- **`test_every_test_module_is_discovered`** (in the suite itself) derives the
  collection rule from the code instead of restating it. A file is collected
  **only if** its name matches `test_*.py` **and** every directory between it
  and the root is an importable package (`__init__.py` present). Measured on an
  otherwise empty tree: `pkg/test_alt.py` with `pkg/__init__.py` gives `Ran 1`;
  the same file without `__init__.py` gives `Ran 0`, because discovery does not
  descend.
  
  Whether a module *contains* tests is decided by running
  `unittest.TestLoader().loadTestsFromModule()` on it in a subprocess, not by
  matching base-class names in the AST. Name matching does not terminate:
  `from unittest.case import TestCase as TC`, `import unittest.case as uc` and
  `import unittest.case` all needed their own branch, and all three were
  measured slipping through. The loader sees all eight import spellings because
  it asks what the class *is*, not what it is called.

  The scan is **fail-closed against accidents, not against a candidate that
  lies about itself.** The child process reports one record per candidate file,
  and a candidate only counts as clean if its record arrives: a non-zero exit,
  a timeout, or a missing record is reported as a violation rather than being
  read as "nothing found". Measured before that check: a candidate calling
  `os._exit(0)` emptied the result to `[]` and hid a real violation. The record
  schema is checked too, by the same rule. Every record must name a file the
  parent actually sent, carry one of the two known kinds, supply exactly three
  fields, and be the *only* record for that file; a count must be a non-negative
  integer. Anything else is a violation rather than "clean" or a crash. Measured
  before those checks: a non-numeric count raised `ValueError` out of the scan;
  a negative count was parsed as `-3 test`; `FOO` in the kind field was treated
  as `TEST`; and a second record for the same file silently overwrote the first,
  so `5` followed by `0` reported the file as clean — a real violation, masked.

  What it does **not** do: the child is a process, not a sandbox. A candidate
  that knows the record format can write its own clean record, flush it, and
  then call `os._exit(0)`; measured — `print('__KESIF__\tTEST\tyardimci.py\t0',
  flush=True)` followed by `os._exit(0)` returns `[]` while the file really does
  define a test class. The `flush=True` is load-bearing: without it stdout is
  block-buffered into the pipe and `_exit` skips the flush, so the same file is
  reported as `taranamadı … fail-closed` instead (also measured).
  Closing that is not possible from inside the scanned process: any channel the
  child can write, the candidate can write too. So the guard's threat model is
  a mistake — a module renamed out of pattern, a missing `__init__.py` — not
  sabotage. A file committed with the intent to defeat this guard could equally
  delete the test.

  Two details make the loader agree with real discovery. The child puts the
  root on `sys.path` — measured: without it, `import ortak` inside a sibling
  test module fails with `ModuleNotFoundError` and a clean tree turns red.
  Second, how a file is imported depends on whether it sits inside a package:
  package files are imported by their dotted name, so `from . import ortak`
  works, and everything else is loaded from its path. Loaded-from-path modules
  are registered in `sys.modules`, without which a module that uses
  `from __future__ import annotations` raises `AttributeError` — measured, and
  the trigger is the future import, not `@dataclass`: a plain `@dataclass`
  imports cleanly without the registration. The package rule itself is computed
  once, in `paket_mi()`, and handed to the child as a `[path, is_package]` pair;
  it is not reimplemented there, because two copies of the rule could drift
  apart silently. The test for that asserts **behaviour, not a name**: one file
  that uses a relative import is scanned twice, once with the flag set and once
  without, and the two outcomes must differ. A child that quietly computed the
  rule itself, or ignored the flag, makes both runs agree and fails.

  An earlier version of that test asserted `"def paket_mi"` was absent from the
  child script — a name match. Measured: a copy under a different name, or a
  child that simply hard-coded `paket = True`, left the test green while
  breaking exactly the property it was supposed to protect. The name check was
  removed; the behavioural one replaced it.
- **`Test count`** asserts `Ran` equals a pinned constant. That is a canary, not
  a derivation — bump it in the same commit when you add or remove tests on
  purpose. It catches the other half: tests deleted from a module that still
  runs, which no in-suite test can notice.

No `pip install` step: the suite is standard library only. If a test ever needs
a third-party package, it should fail in CI rather than pass because of an
accidental runner dependency.

The `gate` job captures each module's output with `out=$(...) || rc=$?` rather
than `out=$(...); rc=$?`. GitHub runs `run:` under `bash -e`, so the first form
is required: with the second, a module that exits non-zero aborts the step
before the `rc=$?` line, and the log shows only the modules that already
passed. Measured with a deliberately failing module: the old form printed 1 of
3 modules, the current form prints 3 of 3 and reports the failure.

---

## Limits — read before relying on it

- **macOS is the only tested platform.** Linux was not tried. `saglik` and the
  scheduled-refresh path are macOS-specific.
- **`saglik` contains sections specific to the author's machine** (a Lean/elan
  block, launchd job names). They print `YOK` ("absent") elsewhere — they do
  not fail, but they are noise.
- **Not a general-purpose indexer.** It indexes what you point it at; it does
  not watch the filesystem. Refresh is something you run.
- **The content index extracts text; it does not OCR.** A scanned PDF has no
  searchable text.
- **No ranking.** Results are matches, in index order. This is a lookup tool,
  not a search engine.

---

## Licence

MIT — see `LICENSE`.
