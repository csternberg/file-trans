# file-trans

A command-line tool that renames files and folders by translating their names into English. One script, any source language.

```bash
file-trans -i ru -r -d -v          # preview: Russian names, recursive
file-trans -i ru -r -l renames.jsonl   # rename for real, recording every change
```

Built-in languages: Russian (`ru`), Spanish (`es`), Portuguese (`pt`), French (`fr`), Japanese (`jp`), Chinese (`cn`), Thai (`thai`). Any other language Google Translate supports works too (`-i de`, `-i it`, `-i ko`, ...). See [Adding a new language](#adding-a-new-language).

The tool works on the **current directory**. File extensions are never changed. Hidden files and folders (names starting with `.`, such as `.git` or `.env`), and everything inside them, are left alone.

**Privacy:** the names being translated are sent to Google Translate and, if that fails, to MyMemory. Don't run it on names you wouldn't share with those services. File contents are never read or sent.

## Install

Requires Python 3.8+.

```bash
pip install -r requirements.txt
```

Put `file-trans.py` in a folder on your PATH (or run it with `python file-trans.py ...`).

### Short per-language commands (optional)

The tool can pick its language from the name it was started with, so `ru-trans ...` means `file-trans -i ru ...`:

- **Windows:** the `*-trans.cmd` files in this repo (`ru-trans.cmd`, `es-trans.cmd`, ...) are one-line shims. Keep them in the same folder as `file-trans.py`.
- **Linux / macOS:** make a link (not a copy: copies stop receiving fixes):
  ```bash
  chmod +x file-trans.py
  ln -s file-trans.py ru-trans      # or ru-trans.py; also works with a hard link
  ```
  The language is taken from the link's name (`<code>-trans`), e.g. `ja-trans`, `de-trans`. An explicit `-i` always wins.

## Usage

Always preview first with a dry run:

```bash
cd /path/to/folder
file-trans -i es -d -v      # preview
file-trans -i es            # rename for real
```

| Flag | Meaning |
|---|---|
| `-i CODE`, `--international CODE` | Language to translate **from** (`ru`, `es`, `pt`, `fr`, `jp`, `cn`, `thai`, or any Google Translate code such as `de`, `ko`). Optional if started as `<code>-trans` |
| `--list-languages` | List the built-in languages |
| `-r` | Recurse into subfolders |
| `-d`, `--dryrun` | Show what would be renamed, change nothing |
| `-v`, `--verbose` | Show each translation |
| `-l FILE`, `--log FILE` | Record every rename in FILE (this file is also the plan and undo file) |
| `-a FILE`, `--apply FILE` | Execute the plan saved by an earlier dry run `-d -l FILE`, with no rescan or translation (add `-d` to preview) |
| `-u FILE`, `--undo FILE` | Undo the last real run recorded in FILE (add `-d` to preview) |
| `-F`, `--files-only` | Only files |
| `-D`, `--dirs-only` | Only directories |
| `--heartbeat SECS` | Print a status line every SECS seconds (default 10, `0` = off) saying what the script is doing |
| `--no-cache` | Don't read/write the translation cache |
| `--no-google` | Skip Google and use MyMemory only |
| `--force` | Continue even if the startup self-test fails (falls back to transliteration) |
| `--debug` | Print the real error behind failed translations |
| `--version` | Show version |

## Plan, apply, undo

On a large tree the slow parts are scanning the folders and translating. Do them **once**, review the result, then apply exactly that plan:

```bash
file-trans -i ru -r -d -l plan.jsonl     # 1. dry run, saving the plan
                                         # 2. review plan.jsonl (optionally edit a "new" name)
file-trans -a plan.jsonl -d              # 3. preview the apply
file-trans -a plan.jsonl                 # 4. rename exactly the planned items, fast, offline
file-trans -u plan.jsonl                 # 5. undo, if needed (-d to preview)
```

- `-a` does **no rescan, no translation and no network access**. Files added after the dry run are not picked up; re-run the dry run to include them.
- It uses the **last run** in the file, and only if that run is a dry run. After applying, the file's last run is a real run, so applying twice does nothing.
- Each rename is re-checked first: a source that no longer exists is skipped and reported; if the target name is now taken, `_01`, `_02`... is added; any path outside the plan's root folder, or a rename that would move an item to another folder, is **refused**.
- The plan is plain text (JSON Lines, one record per rename), so you can fix a bad translation by editing a record's `"new"` path before applying (keep it in the same folder).
- The log is appended to, never overwritten, and stores absolute paths, so `-a` and `-u` work from any directory. `-u` reverses the most recent real run; items that were moved or deleted, or whose original name is now taken, are skipped and reported, never overwritten.
- The dry run already plans collision-free names (`Hello_01.txt`), so what you preview is what you get.

## How it works

- **Backends:** Google Translate (free endpoint, rate-limited and paced), then MyMemory, then an offline transliteration fallback.
- **Two passes:** it first translates every distinct name (no disk changes), then renames deepest-first, so files inside a folder are renamed before the folder.
- **Phrase mode (default for most languages):** the whole filename is translated as one phrase, for context. Underscores become spaces, HTML entities are decoded, and characters Windows rejects are removed or replaced. Chinese and Thai translate each run of their characters separately.
- **Cache:** translations are saved in `.<code>_trans_cache.json` in the working directory so interrupted or rate-limited runs resume cheaply. A dry run fills it, so the real run reuses it. Offline transliterations (used when both services fail) are not saved, so those names are translated again next time.
- **Safety:** a startup self-test aborts before renaming anything if no translation backend works; the tool skips its own script, its log file and all hidden items.

## Adding a new language

You can add a language without any programming beyond editing one table.

### 1. Try the plain code first

Google Translate language codes work directly, with no editing:

```bash
file-trans -i de -d -v --no-cache      # German
file-trans -i ko -d -v --no-cache      # Korean
```

Common codes: `de` German, `it` Italian, `nl` Dutch, `sv` Swedish, `pl` Polish, `tr` Turkish, `ko` Korean, `ar` Arabic, `hi` Hindi, `el` Greek, `he` Hebrew, `uk` Ukrainian, `id` Indonesian, `vi` Vietnamese. (Full list: Google Translate's supported languages; a wrong code makes the tool say so and list valid choices.)

A plain code treats **any letter** as a word and translates every filename that has letters. That is fine for Latin-script languages, and it works for other scripts too, but names that are already English get sent to the translator as well (they normally come back unchanged). If you want the tool to touch **only** names that contain the language's own script, add a table entry (step 2).

### 2. Add a table entry (for a specific script or custom behaviour)

Open `file-trans.py` and find the `LANGUAGES = { ... }` table near the top. Copy the entry that is closest to your language and edit it. Example, Korean:

```python
"ko":   dict(name="Korean", google="ko", mymemory="ko-KR", probe="안녕하세요",
             segment="[가-힯ᄀ-ᇿ㄰-㆏]+",
             word="[가-힯ᄀ-ᇿ㄰-㆏]",
             phrase=True, accept_unchanged=False, fallback="unidecode"),
```

| Field | What to put |
|---|---|
| `name` | Name shown in messages |
| `google` | Google Translate source code (`ko`, `de`, `zh-CN`, ...) |
| `mymemory` | MyMemory code, usually `xx-XX` (`ko-KR`, `de-DE`, `it-IT`) |
| `probe` | A short word in that language, used by the startup self-test (e.g. "hello") |
| `word` | Regex matching **one character** of the language's script (Unicode ranges, see below) |
| `segment` | The same character class followed by `+` (a run of characters) |
| `phrase` | `True` = translate the whole filename as one phrase (best for most languages); `False` = translate each run of the script's characters separately |
| `accept_unchanged` | `True` for Latin scripts (a word can legitimately stay the same); `False` for other scripts |
| `fallback` | Offline transliteration if no backend works: `"unidecode"` for anything (Russian can use `"ru"`, which needs `pip install transliterate`) |

For a Latin-script language you can base the entry on `_LATIN` instead: `"it": dict(_LATIN, name="Italian", google="it", mymemory="it-IT", probe="ciao"),`.

Common Unicode ranges for `word` / `segment`:

| Script | Range |
|---|---|
| Cyrillic | `Ѐ-ӿ` |
| Greek | `Ͱ-Ͽ` |
| Hebrew | `֐-׿` |
| Arabic | `؀-ۿ` |
| Devanagari (Hindi) | `ऀ-ॿ` |
| Thai | `฀-๿` |
| Hangul (Korean) | `가-힯` (+ `ᄀ-ᇿ㄰-㆏`) |
| Hiragana / Katakana | `぀-ゟ` / `゠-ヿ` |
| CJK ideographs (Chinese, kanji) | `一-鿿` (+ `㐀-䶿`) |
| Any Latin-script letter | `[^\W\d_]` |

### 3. Test it

```bash
mkdir scratch && cd scratch
# create a few files with names in the new language, then:
file-trans -i ko -d -v --no-cache      # self-test should say OK; check the planned names
file-trans -i ko -l test.jsonl         # real run on the scratch folder
file-trans -u test.jsonl               # undo restores the original names
```

### 4. Optional short command

- Windows: copy `ru-trans.cmd` to `ko-trans.cmd` and change `-i ru` to `-i ko`.
- Linux / macOS: `ln -s file-trans.py ko-trans`.

## Caveats

- Machine translation is imperfect. Short names that are valid words in both languages (e.g. `pan.txt` in Spanish) may be translated when you didn't want that. Check the dry run.
- Renames can only be undone if you used `-l`; get into the habit of passing it.
- Logs and cache files contain your file names (logs also full paths). Check them before sharing.
- Free translation endpoints are rate-limited and can block a connection for a while; the tool backs off and falls back to MyMemory, and the heartbeat shows what it is waiting for.

## Disclaimer

Translations are made by machine and can be wrong, misleading or offensive. The authors take no responsibility for faulty translations, or for any consequences of them, including misnamed, hard-to-find or broken files and folders. Check the dry run before renaming, and use `-l` so you can undo. You use this tool at your own risk.

## License

MIT, see [LICENSE](LICENSE).
