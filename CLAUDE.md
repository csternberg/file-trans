# Translators

`file-trans.py` is a single CLI script that renames files/folders in the **current working directory** by translating their names to English. The source language is chosen with `-i CODE` (or by the name the program was started as, e.g. `ru-trans`).

| Code | Language | Mode |
|---|---|---|
| `ru` | Russian (Cyrillic) | whole-filename phrase |
| `es` / `pt` / `fr` | Spanish / Portuguese / French | whole-filename phrase |
| `jp` | Japanese (kana + kanji) | whole-filename phrase |
| `cn` | Chinese (simplified) | per-run of CJK characters |
| `thai` | Thai | per-run of Thai characters |
| any other Google code (`de`, `it`, `ko`, ...) | built on the fly by `generic_language()` | whole-filename phrase, any letter counts as a word |

See README.md for user-facing docs (including "Adding a new language", which users follow without Claude's help — keep it accurate when the `LANGUAGES` table or `generic_language()` change).

## Repo layout

- `file-trans.py` — the whole tool (current, v2.x).
- `ru-trans.cmd`, `es-trans.cmd`, ... — one-line Windows shims: `python "%~dp0file-trans.py" -i <code> %*`.
- `backup/` — the original seven per-language scripts (`ru-trans.py` ... `thai-trans.py`, last versions 1.7.1 / 1.2.1). **Untouched fall-back; do not edit.** Local only (listed in `.gitignore`), so it is absent from clones. Kept until the user signs off on `file-trans.py`; they can be deleted then.

## Conventions

- Dependencies: `deep-translator`, `unidecode`; `transliterate` only for `ru` (imported lazily in `fallback_transliterate`).
- Language selection order: explicit `-i`; else the program name **as typed** (`os.path.basename(sys.argv[0])`, `<code>-trans[.ext]`); else print the language list and exit 2. NEVER use `Path(__file__).resolve()` for this: a symlink `ru-trans -> file-trans.py` must select `ru`. Aliases (`ja`->`jp`, `zh`->`cn`, `th`->`thai`, language names) live in `ALIASES`.
- Language settings are module-level globals set by `configure(code, cfg)` (`GOOGLE_SOURCE`, `MYMEMORY_SOURCE`, `PROBE`, `SEGMENT_RE`, `WORD_RE`, `ACCEPT_UNCHANGED`, `PHRASE_MODE`, `FALLBACK`, `CACHE_FILENAME`, `LANG_CODE/NAME`). The defaults at the top are a generic Latin language. `-u`, `-a`, `--version` and `--list-languages` run **before/without** needing a language or backend.
- Backends, in order: Google (via `deep-translator`, paced to ~2.8 req/s, backoff + 5-min circuit breaker on 429) -> MyMemory -> offline transliteration fallback.
- Translations are cached per directory in `.<code>_trans_cache.json` (`--no-cache` disables). Fallback transliterations (no backend worked) stay in memory (`_untranslated`) and are never written to the cache. The tool skips its own file (typed name and real name), the `--log` file, and every hidden (`.`-prefixed) item below the root with its contents (`.git`, `.env`, caches of all languages).

## Behaviour to preserve

- Only the stem is translated; the extension (`\.[A-Za-z0-9]{1,5}$`, files only) is never touched. Directories have no extension.
- Phrase mode: `_` becomes a space, HTML entities are decoded, `¿ ¡ ? " * < >` are dropped, then `sanitize()` replaces remaining Windows-invalid characters with `-`.
- Rename order is deepest-first. Collisions get `_01`, `_02` suffixes via `unique_path(path, taken=None)`; a dry run passes a `taken` set so planned names are already collision-free and the preview equals the real result. Pass `source=` so a capitals-only rename on a case-insensitive disk is not treated as a collision (`occupied()`; undo uses it too).
- `-l FILE` writes a JSON Lines log (append-only; `run` header written lazily on the first rename; one `rename` record per entry; absolute paths; header fields `tool`, `version`, `time`, `dryrun`, `root`). Format is shared with the old per-language scripts: logs from them still undo (verified). `read_log_runs()` parses it.
- `-u FILE`: reverses the last non-dry run in reverse order, skipping (never overwriting) anything missing or already taken; `-u -d` previews (simulates restored folders via `physical()`).
- `-a FILE` (`apply_plan`): executes the plan of the **last run in the file, only if it is a dry run**; no rescan, no translation, no network, no self-test. Per entry: refuse if old/new is outside the recorded `root` or the rename would change folder (`new.parent != old.parent`); skip if `old` no longer exists; if the target is taken use a fresh `unique_path` (note printed). Appends a real `run` header + `RENAMED`/`FAILED` records to the same file (so `-u` works and a second `-a` refuses). `-a -d` previews. `-r/-F/-D` are ignored (the plan encodes them). Exit code 1 if anything failed/refused. The plan is plain text; users may edit a record's `new` name (same folder) before applying — keep the format stable.
- Heartbeat: a daemon thread prints `[heartbeat hh:mm:ss] <progress> '<item>' | <activity> (for Ns)` every `--heartbeat` seconds (default 10, 0 = off). Code reports state via `set_progress()` (phase, i/N, current item) and `set_activity()`; keep these calls when changing backends or loops. The tree scan, item checks and name collection each report progress (large trees on network drives are slow).
- Startup self-test aborts before touching files if no backend works, unless `--force`.

## Design decision: two-pass (translate all, then rename) — and options considered

Flow: (1) translation pre-pass resolves every distinct name into the cache with no disk changes, then (2) a rename pass walks items deepest-first using cached results (no network). Rename records are logged immediately, so an interruption leaves undo info for what was done.

Finalizing one item at a time (translate -> rename -> next) was considered and **not adopted**: network cost is the same; disk cost is higher interleaved (noticeable on network drives); two-pass means Ctrl-C during translation leaves nothing renamed. Deepest-first order and the up-front path list must be preserved in any design (renaming a folder before its children would make stored child paths stale).

**Possible future options (not implemented; only on request):**
- `--batch N` — translate N names, rename those, continue. Early results + bounded risk; default must stay two-pass; keep deepest-first within/across batches; heartbeat shows batch counters.
- `--offline` — never use the network; report names missing from the cache.
- `pyproject.toml` with a console-script entry point for the GitHub version.

## Testing

No test suite. Verify on a scratch folder (needs network), always with `-d` first:

```bash
PYTHONIOENCODING=utf-8 python file-trans.py -i es -d -v --no-cache
```

On Windows set `PYTHONIOENCODING=utf-8` when output contains non-cp1252 characters. Checks used when `file-trans.py` was built: output equal to the old per-language scripts for ru/es/pt/fr/jp/cn/thai sample names; plain codes (`de`, `ko`); name detection via copy / hard link / `.cmd` shim; own file not renamed; real run + `-u -d` + `-u`; undo of a log written by an old script; `-a` preview/apply/second apply/hand-edit/skip/refusal; heartbeat; run from a different working directory. Repeat the relevant ones after changes. Never test against real data without `-d` first.
