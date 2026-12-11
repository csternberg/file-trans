#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import html
import sys
import json
import time
import argparse
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict

from deep_translator import GoogleTranslator, MyMemoryTranslator
from unidecode import unidecode

try:
    from deep_translator.exceptions import TooManyRequests as DT_TooManyRequests
except Exception:  # library version without this exact class
    DT_TooManyRequests = None


# =========================================================
# VERSION
# =========================================================

VERSION = "2.1.1"
TOOL_NAME = "file-trans"

# Set by configure() once the language is known (see LANGUAGES below).
LANG_CODE = ""
LANG_NAME = ""


# =========================================================
# LANGUAGE CONFIG (defaults = generic Latin-script language; configure() overrides)
# =========================================================

GOOGLE_SOURCE = "auto"
MYMEMORY_SOURCE = "en-GB"
PROBE = "hello"
FALLBACK = "unidecode"

# Characters that make up a "word" in the source language. Only these runs
# are translated; everything else in the filename (digits, separators,
# punctuation, the extension) is left alone.
# (Latin script: we translate runs of letters, and skip digits, '_' and punctuation.
# Words that are already English usually come back unchanged and are left as-is.)
SEGMENT_RE = re.compile(r"([\W\d_]+)")
WORD_RE = re.compile(r"[^\W\d_]")

# Latin-script languages share their alphabet with English, so "translated
# text is identical to the input" is a legitimate answer (e.g. "hotel") and
# not a sign of failure. For non-Latin scripts an unchanged result means the
# backend didn't really translate anything.
ACCEPT_UNCHANGED = True

# Translate the whole filename (minus extension) as ONE phrase, so the
# translator sees real context ("de" -> "of", not "o"). Thai/Chinese runs
# are already whole phrases, so they stay on the per-run path.
PHRASE_MODE = True
EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")

INVALID_CHARS = r'<>:"/\\|?*'

DEBUG = False

# Google's free endpoint documents a hard cap of 5 requests/second.
# We stay comfortably under it instead of hitting the wall and getting
# rate-limited (which is what was silently degrading every rename to
# plain transliteration).
MIN_REQUEST_INTERVAL = 0.35  # ~2.8 req/sec
_last_request_time = 0.0

CACHE_FILENAME = ".trans_cache.json"  # set by configure()

# --- Circuit breaker for Google ---
# A 429 that survives a full backoff sequence isn't a burst-rate problem
# anymore, it means this connection has been flagged and Google will keep
# saying 429 no matter how long we wait between individual requests (this
# can last anywhere from tens of minutes to ~a day). Once that happens we
# stop spending 60+ seconds retrying Google on every single word and just
# skip straight to MyMemory until the cooldown expires.
GOOGLE_COOLDOWN_SECONDS = 300.0
_google_blocked_until = 0.0
_google_breaker_notice_shown = False


# =========================================================
# LANGUAGES
# =========================================================
# One entry per built-in language. Fields:
#   name             shown in messages
#   google / mymemory  source-language codes for the two backends
#   probe            word used by the startup self-test
#   segment / word   regexes: runs of the language's characters / any one of them
#   phrase           True  = translate the whole filename (minus extension) as one phrase
#                    False = translate each run of the language's characters separately
#   accept_unchanged True for Latin scripts ("hotel" -> "hotel" is a valid answer)
#   fallback         offline transliteration used if no backend works: "ru" or "unidecode"
# Any other language code given to -i (e.g. "de", "ko") is built on the fly, see generic_language().

_LATIN = dict(segment=r"[\W\d_]+", word=r"[^\W\d_]", phrase=True,
              accept_unchanged=True, fallback="unidecode")
_JA = "\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF\u3400-\u4DBF\u4E00-\u9FFF\u3005\uFF66-\uFF9F"
_ZH = "\u3400-\u4DBF\u4E00-\u9FFF\u3005"
_TH = "\u0E00-\u0E7F"

LANGUAGES = {
    "ru":   dict(name="Russian", google="ru", mymemory="ru-RU", probe="\u043f\u0440\u0438\u0432\u0435\u0442",
                 segment="[\u0410-\u042f\u0430-\u044f\u0401\u0451]+", word="[\u0410-\u042f\u0430-\u044f\u0401\u0451]",
                 phrase=True, accept_unchanged=False, fallback="ru"),
    "es":   dict(_LATIN, name="Spanish", google="es", mymemory="es-ES", probe="hola"),
    "pt":   dict(_LATIN, name="Portuguese", google="pt", mymemory="pt-PT", probe="ol\u00e1"),
    "fr":   dict(_LATIN, name="French", google="fr", mymemory="fr-FR", probe="bonjour"),
    "jp":   dict(name="Japanese", google="ja", mymemory="ja-JP", probe="\u3053\u3093\u306b\u3061\u306f",
                 segment=f"[{_JA}]+", word=f"[{_JA}]", phrase=True, accept_unchanged=False,
                 fallback="unidecode"),
    "cn":   dict(name="Chinese", google="zh-CN", mymemory="zh-CN", probe="\u4f60\u597d",
                 segment=f"[{_ZH}]+", word=f"[{_ZH}]", phrase=False, accept_unchanged=False,
                 fallback="unidecode"),
    "thai": dict(name="Thai", google="th", mymemory="th-TH", probe="\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35",
                 segment=f"[{_TH}]+", word=f"[{_TH}]", phrase=False, accept_unchanged=False,
                 fallback="unidecode"),
}

# Other spellings accepted for -i (and for the program name, e.g. ja-trans).
ALIASES = {"ja": "jp", "jpn": "jp", "japanese": "jp", "zh": "cn", "zh-cn": "cn", "chinese": "cn",
           "th": "thai", "russian": "ru", "spanish": "es", "portuguese": "pt", "french": "fr"}

# Self-test probe words for generic languages (anything else just probes with "hello",
# which only proves the backend is reachable).
GENERIC_PROBES = {
    "de": "hallo", "it": "ciao", "nl": "hallo", "sv": "hej", "da": "hej", "no": "hei", "fi": "hei",
    "pl": "cze\u015b\u0107", "cs": "ahoj", "tr": "merhaba", "ro": "salut", "hu": "szia", "id": "halo",
    "uk": "\u043f\u0440\u0438\u0432\u0456\u0442", "ko": "\uc548\ub155\ud558\uc138\uc694",
    "ar": "\u0645\u0631\u062d\u0628\u0627", "hi": "\u0928\u092e\u0938\u094d\u0924\u0947",
    "el": "\u03b3\u03b5\u03b9\u03b1", "he": "\u05e9\u05dc\u05d5\u05dd", "iw": "\u05e9\u05dc\u05d5\u05dd",
}


def configure(code: str, cfg: dict):
    """Activate a language: sets the module-level settings the rest of the script uses."""
    global LANG_CODE, LANG_NAME, GOOGLE_SOURCE, MYMEMORY_SOURCE, PROBE, SEGMENT_RE, WORD_RE
    global ACCEPT_UNCHANGED, PHRASE_MODE, FALLBACK, CACHE_FILENAME
    LANG_CODE = code
    LANG_NAME = cfg["name"]
    GOOGLE_SOURCE = cfg["google"]
    MYMEMORY_SOURCE = cfg["mymemory"]
    PROBE = cfg["probe"]
    SEGMENT_RE = re.compile("(" + cfg["segment"] + ")")
    WORD_RE = re.compile(cfg["word"])
    ACCEPT_UNCHANGED = cfg["accept_unchanged"]
    PHRASE_MODE = cfg["phrase"]
    FALLBACK = cfg["fallback"]
    CACHE_FILENAME = f".{code.replace('-', '_')}_trans_cache.json"


def generic_language(code: str) -> Optional[dict]:
    """Build a config for a plain language code that isn't in LANGUAGES (None if unsupported)."""
    try:
        g = GoogleTranslator(source="auto", target="en").get_supported_languages(as_dict=True)
    except Exception:
        g = None
    google = code
    name = code
    if g is not None:
        by_code = {v.lower(): (k, v) for k, v in g.items()}
        if code not in by_code:
            return None
        name, google = by_code[code][0].title(), by_code[code][1]

    mymemory = code
    try:
        m = MyMemoryTranslator(source="en-GB", target="de-DE").get_supported_languages(as_dict=True)
        exact = [v for v in m.values() if v.lower() == code]
        prefixed = [v for v in m.values() if v.lower().startswith(code + "-")]
        mymemory = (exact or prefixed or [code])[0]
    except Exception:
        pass

    # Any letter counts as a word, so this also works for non-Latin scripts; the cost is
    # that names already in English are sent too (they normally come back unchanged).
    return dict(_LATIN, name=name, google=google, mymemory=mymemory, probe=GENERIC_PROBES.get(code, "hello"))


def resolve_language(code: str):
    """Return (code, config) for -i CODE, or (code, None) if it is not a supported language."""
    code = code.strip().lower()
    code = ALIASES.get(code, code)
    if code in LANGUAGES:
        return code, LANGUAGES[code]
    return code, generic_language(code)


def language_from_program_name() -> Optional[str]:
    """'ru-trans.py' / 'ru-trans' / 'ru-trans.cmd' (a link, hard link or copy of this
    script) selects Russian. Uses the name AS TYPED, never the resolved link target,
    otherwise a symlink would always resolve to 'file-trans'."""
    stem = os.path.splitext(os.path.basename(sys.argv[0]))[0]
    m = re.fullmatch(r"([A-Za-z][A-Za-z-]*)-trans", stem, re.IGNORECASE)
    if m and m.group(1).lower() != "file":
        return m.group(1)
    return None


def print_languages():
    print("Built-in languages (-i CODE):")
    for code, cfg in LANGUAGES.items():
        mode = "whole-filename phrase" if cfg["phrase"] else "per run of characters"
        print(f"  {code:<6}{cfg['name']:<12}{mode}")
    print("\nAny other Google Translate language code also works (e.g. -i de, -i it, -i ko),")
    print("translating whole filenames as phrases. Aliases: ja=jp, zh=cn, th=thai.")




def debug(msg: str):
    if DEBUG:
        print(f"[DEBUG] {msg}", file=sys.stderr)


# =========================================================
# HEARTBEAT (so a long or rate-limited run visibly isn't hung)
# =========================================================
# A background thread prints one status line every --heartbeat seconds saying
# what the script is doing right now: overall progress, the item being worked
# on, and the current activity (e.g. waiting on a Google back-off).

_start_time = time.monotonic()
_progress = "starting"
_item = ""
_activity = ""
_activity_since = time.monotonic()
_heartbeat_stop = threading.Event()


def set_activity(msg: str):
    global _activity, _activity_since
    _activity = msg
    _activity_since = time.monotonic()


def set_progress(progress: str, item: str = ""):
    global _progress, _item
    _progress = progress
    _item = item
    set_activity("")


def _heartbeat_loop(interval: float):
    while not _heartbeat_stop.wait(interval):
        now = time.monotonic()
        h, rem = divmod(int(now - _start_time), 3600)
        m, s = divmod(rem, 60)
        item = _item if len(_item) <= 60 else _item[:57] + "..."
        line = f"[heartbeat {h:02d}:{m:02d}:{s:02d}] {_progress}"
        if item:
            line += f" {item!r}"
        line += f" | {_activity or 'working'} (for {int(now - _activity_since)}s)"
        print(line, flush=True)


def start_heartbeat(interval: float):
    if interval and interval > 0:
        threading.Thread(target=_heartbeat_loop, args=(interval,), daemon=True).start()


def stop_heartbeat():
    _heartbeat_stop.set()


def _throttle():
    """Enforce a minimum gap between outgoing translation requests."""
    global _last_request_time
    now = time.monotonic()
    wait = MIN_REQUEST_INTERVAL - (now - _last_request_time)
    if wait > 0:
        time.sleep(wait)
    _last_request_time = time.monotonic()


def _trip_google_breaker():
    global _google_blocked_until, _google_breaker_notice_shown
    _google_blocked_until = time.monotonic() + GOOGLE_COOLDOWN_SECONDS
    if not _google_breaker_notice_shown:
        _google_breaker_notice_shown = True
        print(
            f"\nGoogle Translate keeps returning 'too many requests' even after backing off, "
            f"which means this connection has been temporarily flagged (not just a burst-rate "
            f"thing). Skipping Google for the next {int(GOOGLE_COOLDOWN_SECONDS)}s and using "
            f"MyMemory instead.\n"
        )


def _is_rate_limit_error(e: Exception) -> bool:
    if DT_TooManyRequests is not None and isinstance(e, DT_TooManyRequests):
        return True
    return "too many requests" in str(e).lower() or "429" in str(e)


# =========================================================
# UTILITIES
# =========================================================

def contains_source_script(text: str) -> bool:
    return bool(WORD_RE.search(text))


def sanitize(name: str) -> str:
    for ch in INVALID_CHARS:
        name = name.replace(ch, "-")
    return name.strip().strip(".")


def prepare_phrase(stem: str) -> str:
    """Text actually sent to the translator in phrase mode."""
    return re.sub(r"\s+", " ", stem.replace("_", " ")).strip()


def clean_phrase(text: str) -> str:
    """Tidy a translated phrase: decode HTML entities, drop inverted ¿ ¡ marks."""
    text = html.unescape(text)
    text = re.sub(r'[¿¡?"*<>]', "", text)  # dropped rather than turned into "-"
    return re.sub(r"\s+", " ", text).strip()


def fallback_transliterate(text: str) -> str:
    """Last resort when no online backend works: sound the text out in Latin letters."""
    if FALLBACK == "ru":
        try:
            from transliterate import translit  # only Russian needs this package
            return translit(text, "ru", reversed=True).strip()
        except Exception as e:
            debug(f"transliterate failed for {text!r}: {e}; using unidecode")
    return unidecode(text).strip()


def _usable(result: Optional[str], text: str) -> bool:
    if not result or not result.strip():
        return False
    return ACCEPT_UNCHANGED or result != text


# =========================================================
# CACHE (on-disk, so a rate-limited or interrupted run doesn't
# have to re-translate words it already resolved)
# =========================================================

def load_cache(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        debug(f"Could not read cache {path}: {e}")
        return {}


# Names no backend could translate. Their transliterations are used for this
# run only and never written to disk, so a later run tries to translate them again.
_untranslated = set()


def save_cache(path: Path, cache: Dict[str, str]):
    try:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in cache.items() if k not in _untranslated}, f, ensure_ascii=False, indent=0, sort_keys=True)
        tmp.replace(path)
    except Exception as e:
        debug(f"Could not write cache {path}: {e}")


# =========================================================
# TRANSLATION BACKENDS
# =========================================================

def try_google(text: str, max_rate_limit_retries: int = 3, use_breaker: bool = True) -> Optional[str]:
    """
    One real translation attempt via Google, paced under the documented
    5 req/sec cap. On a TooManyRequests response specifically, this backs
    off and retries a few times (rather than immediately giving up on real
    translation and silently transliterating instead) -- but if it's still
    being rate-limited after that, it trips the circuit breaker so we don't
    waste minutes repeating this same dead-end for every subsequent word.
    """
    global _google_blocked_until

    if use_breaker and time.monotonic() < _google_blocked_until:
        remaining = _google_blocked_until - time.monotonic()
        debug(f"Google still cooling down ({remaining:.0f}s left); skipping request for {text!r}")
        return None

    backoff = 2.0
    for attempt in range(max_rate_limit_retries):
        _throttle()
        set_activity(f"asking Google (attempt {attempt + 1}/{max_rate_limit_retries})")
        try:
            result = GoogleTranslator(source=GOOGLE_SOURCE, target="en").translate(text)
            if _usable(result, text):
                return result
            debug(f"Google returned empty/unchanged for {text!r}: {result!r}")
            return None
        except Exception as e:
            if _is_rate_limit_error(e):
                if attempt < max_rate_limit_retries - 1:
                    debug(f"Google rate-limited on {text!r} (attempt {attempt + 1}/"
                          f"{max_rate_limit_retries}); backing off {backoff:.1f}s")
                    set_activity(f"Google rate-limited; backing off {backoff:.0f}s before retry")
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30.0)
                continue
            debug(f"GoogleTranslator failed for {text!r}: {type(e).__name__}: {e}")
            return None

    debug(f"Google still rate-limited on {text!r} after {max_rate_limit_retries} attempts; giving up on it for now")
    if use_breaker:
        _trip_google_breaker()
    return None


def try_mymemory(text: str) -> Optional[str]:
    try:
        _throttle()
        set_activity("asking MyMemory")
        result = MyMemoryTranslator(source=MYMEMORY_SOURCE, target="en-GB").translate(text)
        if _usable(result, text):
            return result
        debug(f"MyMemory returned empty/unchanged for {text!r}: {result!r}")
    except Exception as e:
        debug(f"MyMemoryTranslator failed for {text!r}: {type(e).__name__}: {e}")
    return None


def translate_fresh(text: str, use_google: bool = True) -> str:
    """Actually hit the network (no cache). Only called on a cache miss."""
    if use_google:
        result = try_google(text)
        if result:
            return result

    result = try_mymemory(text)
    if result:
        return result

    debug(f"All translation backends failed for {text!r}; transliterating instead")
    _untranslated.add(text)
    return fallback_transliterate(text)


def translate_cached(text: str, cache: Dict[str, str], cache_path: Optional[Path],
                      use_google: bool = True) -> str:
    if text in cache:
        return cache[text]
    result = translate_fresh(text, use_google=use_google)
    cache[text] = result
    if cache_path is not None:
        save_cache(cache_path, cache)
    return result


# =========================================================
# NAME PROCESSING
# =========================================================

def split_name(name: str, is_dir: bool):
    """Split into (stem, extension). Extensions are never translated."""
    if is_dir:
        return name, ""
    m = EXT_RE.search(name)  # a real extension: short, no spaces
    if not m or m.start() == 0:  # no extension, or dotfile like ".bashrc"
        return name, ""
    return name[:m.start()], m.group(0)


def source_fragments(name: str, is_dir: bool = False):
    """All distinct source-language word-fragments inside a filename."""
    stem, _ = split_name(name, is_dir)
    if PHRASE_MODE:
        return [prepare_phrase(stem)] if contains_source_script(stem) else []
    parts = SEGMENT_RE.split(stem)
    return [p for p in parts if contains_source_script(p)]


def process_name(name: str, cache: Dict[str, str], cache_path: Optional[Path],
                  use_google: bool = True, is_dir: bool = False) -> str:
    stem, ext = split_name(name, is_dir)
    if not contains_source_script(stem):
        return name

    if PHRASE_MODE:
        translated = translate_cached(prepare_phrase(stem), cache, cache_path, use_google=use_google)
        return sanitize(clean_phrase(translated)) + ext

    parts = SEGMENT_RE.split(stem)
    out = []

    for p in parts:
        if contains_source_script(p):
            out.append(translate_cached(p, cache, cache_path, use_google=use_google))
        else:
            out.append(p)

    return sanitize("".join(out)) + ext


def occupied(target: Path, source: Optional[Path] = None) -> bool:
    """True if `target` belongs to something else. On a case-insensitive disk
    'Hotel' "exists" when only 'hotel' does; renaming one to the other is fine."""
    if not target.exists():
        return False
    if source is None or target.name.casefold() != source.name.casefold():
        return True
    try:
        return not os.path.samefile(source, target) or target.name in os.listdir(target.parent)
    except OSError:
        return True


def unique_path(path: Path, taken: Optional[set] = None, source: Optional[Path] = None) -> Path:
    """First free name: path itself, else _01, _02... `taken` holds names already
    claimed by earlier items in a run that doesn't really rename (dry run / preview).
    `source` is the item being renamed, so it doesn't collide with itself."""
    def free(p: Path) -> bool:
        return not occupied(p, source) and (taken is None or _key(p) not in taken)

    if free(path):
        return path

    base = path.stem
    suffix = path.suffix
    parent = path.parent

    i = 1
    while True:
        candidate = parent / f"{base}_{i:02d}{suffix}"
        if free(candidate):
            return candidate
        i += 1


def safe_rename(src: Path, dst: Path):
    try:
        src.rename(dst)
        return True
    except PermissionError:
        try:
            os.chmod(src, 0o666)
            src.rename(dst)
            return True
        except Exception:
            return False
    except Exception:
        return False


# =========================================================
# STARTUP SELF-TEST
# =========================================================

def self_test_translation(cache: Dict[str, str], cache_path: Optional[Path],
                           use_google: bool = True) -> bool:
    """
    Runs once at startup so a broken translation backend is reported loudly
    up front, instead of silently degrading the whole batch to
    transliteration with no indication anything is wrong. If Google is
    currently blocked, this is also what trips the circuit breaker before
    the batch starts, so the whole run goes straight to MyMemory instead of
    re-discovering the block (slowly) on every single word.
    """
    print("Checking translation service...", end=" ", flush=True)
    set_progress("startup self-test")
    probe = PROBE

    if not use_google:
        result = try_mymemory(probe)
        if result:
            print(f"OK (MyMemory: {probe!r} -> {result!r}) [Google skipped via --no-google]")
            return True
        print("FAILED")
        print("\nWARNING: MyMemory is unreachable and Google was skipped (--no-google). "
              "Filenames will be transliterated instead of translated.\n")
        return False

    result = try_google(probe, max_rate_limit_retries=2)
    if result:
        print(f"OK (Google: {probe!r} -> {result!r})")
        return True

    result = try_mymemory(probe)
    if result:
        print(f"OK (MyMemory: {probe!r} -> {result!r})")
        print("Note: Google Translate backend failed; using MyMemory instead. "
              "Run with --debug to see why Google failed.")
        return True

    print("FAILED")
    print(
        "\nWARNING: No online translation backend is reachable right now.\n"
        f"{LANG_NAME} filenames will be TRANSLITERATED (sounded out in plain Latin letters)\n"
        "instead of TRANSLATED (converted to real English words), e.g.\n"
        f"  {probe!r} -> {fallback_transliterate(probe)!r}   (transliteration, what you're getting now)\n"
        f"  {probe!r} -> 'hello'    (real translation, what you want)\n\n"
        "Common causes:\n"
        "  - No internet access from this machine/script right now\n"
        "  - A firewall/proxy/VPN blocking translate.google.com or api.mymemory.translated.net\n"
        "  - Google changed their free translate endpoint (try: pip install --upgrade deep-translator)\n"
        "  - This IP is still rate-limited from a previous run (wait a bit and retry)\n"
        "\nRe-run with --debug to print the exact exception for each failed call.\n"
    )
    return False


# =========================================================
# LOG / UNDO
# =========================================================
# The log (-l FILE) is JSON Lines: a "run" header line per run, then one line
# per rename. It doubles as the undo file: -u FILE reverses the most recent
# real (non-dry-run) run recorded in it. Logs are appended to, never
# overwritten, so an earlier run's undo information is never lost.

def log_write(path: Optional[Path], record: dict):
    if path is None:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"WARNING: could not write log {path}: {e}")


def read_log_runs(log_path: Path):
    """Parse a log file into a list of {"info": run header, "entries": [rename records]}."""
    runs = []
    with open(log_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue  # not a log line we wrote
            if not isinstance(rec, dict):
                continue
            if rec.get("type") == "run":
                runs.append({"info": rec, "entries": []})
            elif rec.get("type") == "rename" and runs:
                runs[-1]["entries"].append(rec)
    return runs


def undo(log_path: Path, dryrun: bool = False, verbose: bool = False) -> int:
    """Reverse the last real run recorded in a log file. Returns an exit code."""
    if not log_path.exists():
        print(f"Log file not found: {log_path}")
        return 1

    runs = read_log_runs(log_path)

    real_runs = [r for r in runs if not r["info"].get("dryrun")]
    if not real_runs:
        print("Nothing to undo: this log has no real (non-dry-run) run in it.")
        return 1

    run = real_runs[-1]
    entries = [e for e in run["entries"] if e.get("status") == "RENAMED"]
    info = run["info"]
    print(f"Undoing {len(entries)} rename(s) from the run of {info.get('time', '?')} "
          f"({info.get('tool', '?')} {info.get('version', '')}) in {info.get('root', '?')}\n")

    undone = skipped = failed = 0
    simulated = []  # dry-run only: (restored_name, current_physical_name) of folders

    def physical(path: Path) -> Path:
        # In a dry run nothing is really restored, so a path inside a folder
        # we pretend to have restored still lives under the folder's new name.
        for restored, current in simulated:
            try:
                return current / path.relative_to(restored)
            except ValueError:
                pass
        return path

    # Reverse order: a folder rename is undone before the renames of things
    # inside it, which is exactly the state those later entries were recorded in.
    for e in reversed(entries):
        old, new = Path(e["old"]), Path(e["new"])

        if not (physical(new) if dryrun else new).exists():
            print(f"[SKIPPED] {new} no longer exists (moved or deleted since)")
            skipped += 1
        elif occupied(old, physical(new) if dryrun else new):
            print(f"[SKIPPED] {old} already exists, not overwriting; left {new} as is")
            skipped += 1
        elif dryrun:
            print(f"[DRYRUN-UNDO] {new} -> {old}")
            simulated.append((old, new))
            undone += 1
        elif safe_rename(new, old):
            if verbose:
                print(f"[UNDONE] {new} -> {old}")
            undone += 1
        else:
            print(f"[FAILED] {new} -> {old}")
            failed += 1

    label = "would be restored" if dryrun else "restored"
    print(f"\n{undone} {label}, {skipped} skipped, {failed} failed.")
    return 1 if failed else 0


# =========================================================
# APPLY (execute a saved dry-run plan)
# =========================================================

def _key(path: Path) -> str:
    """Normalised path used for comparisons (case-insensitive on Windows)."""
    return os.path.normcase(os.path.abspath(path))


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(_key(path)).relative_to(Path(_key(root)))
        return True
    except ValueError:
        return False


def apply_plan(plan_path: Path, dryrun: bool = False, verbose: bool = False) -> int:
    """
    Execute the plan recorded by an earlier dry run (-d -l FILE): no rescan, no
    translation, no network. Only the LAST run in the file is used, and only if
    it is a dry run, so a plan can't be applied twice. Every rename is re-checked
    first, and the applied renames are appended to the same file (so -u undoes them).
    """
    if not plan_path.exists():
        print(f"Plan file not found: {plan_path}")
        return 1

    runs = read_log_runs(plan_path)
    if not runs:
        print("No runs found in this file. Create a plan with: -d -l FILE")
        return 1

    last = runs[-1]
    info = last["info"]
    if not info.get("dryrun"):
        print("Nothing to apply: the most recent run in this file is a real run "
              "(the plan was already applied, or no dry run followed it).\n"
              "Create a plan first with: -d -l FILE")
        return 1

    entries = [e for e in last["entries"] if e.get("status") == "DRYRUN"]
    if not entries:
        print("The dry run in this file planned no renames.")
        return 0

    root = Path(info.get("root", ""))
    if not info.get("root") or not root.is_dir():
        print(f"Plan root folder not found: {info.get('root')!r}")
        return 1

    print(f"{'Previewing' if dryrun else 'Applying'} {len(entries)} planned rename(s) from the dry run of "
          f"{info.get('time', '?')} ({info.get('tool', '?')}) in {root}\n")

    done = skipped = refused = failed = 0
    header_written = False
    taken = set() if dryrun else None  # preview only: targets already claimed by earlier items

    for e in entries:
        old, planned = Path(e["old"]), Path(e["new"])

        if not (_inside(old, root) and _inside(planned, root)):
            print(f"[REFUSED] outside the plan's root folder: {old} -> {planned}")
            refused += 1
            continue
        if _key(old.parent) != _key(planned.parent):
            print(f"[REFUSED] a rename must stay in the same folder: {old} -> {planned}")
            refused += 1
            continue
        if not old.exists():
            print(f"[SKIPPED] {old} no longer exists")
            skipped += 1
            continue

        target = unique_path(planned, taken, source=old)
        note = f"  (name differs from plan: {planned.name!r} was taken)" if target != planned else ""

        if dryrun:
            taken.add(_key(target))
            print(f"[DRYRUN-APPLY] {old} -> {target}{note}")
            done += 1
            continue

        ok = safe_rename(old, target)
        if not header_written:
            log_write(plan_path, {"type": "run", "tool": f"{TOOL_NAME}:apply", "version": VERSION,
                                  "time": datetime.now().isoformat(timespec="seconds"),
                                  "dryrun": False, "root": str(root), "applied_from": info.get("time")})
            header_written = True
        log_write(plan_path, {"type": "rename", "status": "RENAMED" if ok else "FAILED",
                              "old": str(old), "new": str(target)})
        if ok:
            done += 1
            if verbose or note:
                print(f"[RENAMED] {old} -> {target}{note}")
        else:
            print(f"[FAILED] {old} -> {target}")
            failed += 1

    label = "would be renamed" if dryrun else "renamed"
    print(f"\n{done} {label}, {skipped} skipped, {refused} refused, {failed} failed."
          + ("" if dryrun or not done else f"  (undo with: -u {plan_path})"))
    return 1 if (failed or refused) else 0


# =========================================================
# PROCESSING
# =========================================================

def process(root: Path, args, cache: Dict[str, str], cache_path: Optional[Path]):
    log_path = Path(args.log) if args.log else None
    run_header_written = False

    def log_entry(status: str, old: Path, new: Path):
        # The run header is only written once there is a rename to record, so
        # a run that changes nothing can never shadow an earlier run's undo info.
        nonlocal run_header_written
        if log_path is None:
            return
        if not run_header_written:
            log_write(log_path, {"type": "run", "tool": f"{TOOL_NAME}:{LANG_CODE}", "version": VERSION,
                                 "time": datetime.now().isoformat(timespec="seconds"),
                                 "dryrun": bool(args.dryrun), "root": str(root)})
            run_header_written = True
        log_write(log_path, {"type": "rename", "status": status, "old": str(old), "new": str(new)})

    # Listing a big tree (especially on a network drive) can take minutes, so
    # report the running count to the heartbeat.
    items = []
    for entry in (root.rglob("*") if args.r else root.iterdir()):
        items.append(entry)
        set_progress(f"scanning folder tree: {len(items)} items found so far", entry.name)

    # deepest-first (safe for folder renames)
    items.sort(key=lambda x: len(x.parts), reverse=True)

    # never touch this tool's own files (the name it was started as, and the real file)
    protected = {CACHE_FILENAME, Path(__file__).name, Path(__file__).resolve().name,
                 os.path.basename(sys.argv[0])}
    if args.log:
        protected.add(Path(args.log).name)

    # apply the same filters used later, so the pre-translation pass only
    # resolves words we'll actually need
    filtered = []
    for n, path in enumerate(items, 1):
        set_progress(f"checking items {n}/{len(items)}", path.name)
        if not path.exists():
            continue
        if path.name in protected:
            continue
        # hidden items and everything inside them (.git, .env, caches of any language)
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if args.files_only and path.is_dir():
            continue
        if args.dirs_only and path.is_file():
            continue
        filtered.append(path)

    # -------------------------
    # PRE-PASS: resolve every distinct fragment once
    # -------------------------
    # Filenames commonly repeat words. Deduplicating collapses hundreds of
    # file renames into a handful of actual network requests, which is what
    # keeps us under the rate limit in practice (on top of the
    # pacing/backoff in try_google).
    pending = set()
    set_progress(f"collecting names to translate ({len(filtered)} items)")
    for path in filtered:
        for frag in source_fragments(path.name, path.is_dir()):
            if frag not in cache:
                pending.add(frag)

    if pending:
        print(f"Translating {len(pending)} unique {'name(s)' if PHRASE_MODE else 'word(s)'}...\n")
        for i, frag in enumerate(sorted(pending), 1):
            set_progress(f"translating {i}/{len(pending)}", frag)
            translated = translate_cached(frag, cache, cache_path, use_google=not args.no_google)
            if args.verbose:
                print(f"  [{i}/{len(pending)}] {frag!r} -> {translated!r}")

    print("\nScanning...\n")

    planned_targets = set()  # dry run only: renames nothing, so remember names already planned
    for idx, path in enumerate(filtered, 1):
        if not path.exists():
            continue

        old_name = path.name
        set_progress(f"renaming {idx}/{len(filtered)}", old_name)
        new_name = process_name(old_name, cache, cache_path,
                                use_google=not args.no_google, is_dir=path.is_dir())

        if new_name == old_name:
            continue

        new_path = unique_path(path.with_name(new_name), planned_targets if args.dryrun else None,
                               source=path)
        if args.dryrun:
            planned_targets.add(_key(new_path))

        # -------------------------
        # DRY RUN
        # -------------------------
        if args.dryrun:
            msg = f"[DRYRUN] {path} -> {new_path}"
            if args.verbose:
                print(msg)
            log_entry("DRYRUN", path, new_path)
            continue

        # -------------------------
        # EXECUTE
        # -------------------------
        success = safe_rename(path, new_path)

        if success:
            msg = f"[RENAMED] {path} -> {new_path}"
        else:
            msg = f"[FAILED] {path} -> {new_path}"

        print(msg)
        log_entry("RENAMED" if success else "FAILED", path, new_path)

    # -------------------------
    # LOG OUTPUT
    # -------------------------
    if log_path is not None and run_header_written:
        print(f"\nLog written: {args.log}  (undo with: -u {args.log})")


# =========================================================
# CLI (CASE INSENSITIVE)
# =========================================================

class CaseInsensitiveParser(argparse.ArgumentParser):
    def parse_args(self, args=None, namespace=None):
        if args is None:
            args = sys.argv[1:]

        # Only fold case for a short flag that ISN'T already a recognized
        # option (e.g. a typo'd -R for -r). A flag that's already defined
        # exactly as typed -- like -D vs -d, which mean different things --
        # is left alone. Blindly lowercasing everything used to make -D
        # (dirs-only) silently collide with -d (dryrun) and become
        # unreachable from the command line.
        known = set(self._option_string_actions.keys())

        normalized = []
        for a in args:
            if a.startswith("-") and not a.startswith("--") and a not in known:
                lowered = a.lower()
                if lowered in known:
                    a = lowered
            normalized.append(a)

        return super().parse_args(normalized, namespace)


def print_version():
    suffix = f" [{LANG_CODE}]" if LANG_CODE else ""
    print(f"{TOOL_NAME} version {VERSION}{suffix}")


# =========================================================
# MAIN
# =========================================================

def main():
    global DEBUG

    parser = CaseInsensitiveParser(add_help=True)

    # -------------------------
    # CORE SWITCHES
    # -------------------------
    parser.add_argument("-i", "--international", metavar="CODE",
                         help="Source language to translate FROM, e.g. ru, es, pt, fr, jp, cn, thai, "
                              "or any Google Translate code such as de, it, ko "
                              "(optional if the program is named <code>-trans, e.g. ru-trans.py)")
    parser.add_argument("--list-languages", action="store_true", help="List the built-in languages")
    parser.add_argument("-r", action="store_true", help="Recursive")
    parser.add_argument("-l", "--log", help="Log file path (also the undo file; appended to, never overwritten)")
    parser.add_argument("-u", "--undo", metavar="LOGFILE",
                         help="Undo the last real run recorded in LOGFILE (combine with -d to preview)")
    parser.add_argument("-a", "--apply", metavar="PLANFILE",
                         help="Apply the plan from an earlier dry run saved with -d -l PLANFILE: "
                              "no rescan, no translation, no network (combine with -d to preview)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")

    # DRYRUN (default = OFF)
    parser.add_argument("-d", "--dryrun", action="store_true", help="Dry run mode")

    parser.add_argument("-F", "--files-only", action="store_true", help="Only files")
    parser.add_argument("-D", "--dirs-only", action="store_true", help="Only directories")

    parser.add_argument("--debug", action="store_true",
                         help="Print the real exception behind every failed translation attempt")
    parser.add_argument("--force", action="store_true",
                         help="Proceed even if the startup translation self-test fails "
                              "(falls back to pure transliteration for everything)")
    parser.add_argument("--no-cache", action="store_true",
                         help="Don't read/write the on-disk translation cache")
    parser.add_argument("--no-google", action="store_true",
                         help="Skip Google entirely and go straight to MyMemory "
                              "(use this once you know Google is currently blocking you, "
                              "to skip the self-test's detection delay)")

    parser.add_argument("--heartbeat", type=float, default=10.0, metavar="SECS",
                         help="Print a status line every SECS seconds showing what the script is doing "
                              "(default 10, 0 = off)")

    parser.add_argument("--version", action="store_true", help="Show version")

    args = parser.parse_args()

    DEBUG = args.debug

    # undo shortcut (no translation backend needed)
    if args.undo:
        sys.exit(undo(Path(args.undo), dryrun=args.dryrun, verbose=args.verbose))

    # apply shortcut (executes a saved plan; needs no language or translation backend)
    if args.apply:
        sys.exit(apply_plan(Path(args.apply), dryrun=args.dryrun, verbose=args.verbose))

    # language: -i wins, else the name this program was started as (ru-trans.py -> ru)
    code = args.international or language_from_program_name()
    cfg = None
    if code:
        code, cfg = resolve_language(code)
        if cfg is None:
            print(f"Unknown language code {code!r}: not a built-in language and not a Google Translate code.\n")
            print_languages()
            sys.exit(2)
        configure(code, cfg)

    # version shortcut
    if args.version:
        print_version()
        return

    if args.list_languages:
        print_languages()
        return

    if cfg is None:
        print("No language selected. Use -i CODE (or start the program as <code>-trans.py).\n")
        print_languages()
        sys.exit(2)

    start_heartbeat(args.heartbeat)

    root = Path(".").resolve()
    cache_path = None if args.no_cache else (root / CACHE_FILENAME)
    cache = {} if args.no_cache else load_cache(cache_path)

    print(f"{TOOL_NAME} {VERSION} [{LANG_CODE}]")
    print(f"{LANG_NAME} filename translator starting...\n")
    if cache_path is not None and cache:
        print(f"Loaded {len(cache)} cached translation(s) from {cache_path.name}\n")

    if not self_test_translation(cache, cache_path, use_google=not args.no_google) and not args.force:
        print("Aborting before touching any files. Fix the translation backend, or re-run with --force")
        print("to proceed anyway with transliteration only.")
        sys.exit(1)

    process(root, args, cache, cache_path)

    stop_heartbeat()
    print("\nDone.")


if __name__ == "__main__":
    main()
