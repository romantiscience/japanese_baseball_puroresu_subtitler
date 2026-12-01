# Japan Sports Subtitler

A tool that turns a Japanese **or Chinese** sports recording into English subtitles with
correct timing. Sport modes are **baseball** and **pro wrestling** (Japanese), and
**football** and **basketball** (Chinese), so the vocabulary is right instead of generic.

This page explains what it does, what you need to install, and how to start it.
You do the installing; nothing is installed for you.

---

## What it does, step by step

1. **Gets the audio.** FFmpeg takes the sound out of your video and converts it to a
   small mono WAV file.
2. **Writes down the commentary.** A speech model runs on your own PC and produces a
   Japanese or Chinese transcript with timestamps. Japanese defaults to Kotoba-Whisper;
   Chinese defaults to Whisper large-v3 (Kotoba only speaks Japanese).
3. **(Optional) makes the source readable.** A cleanup pass rewrites the Japanese/Chinese
   into proper subtitles in its own language first — merged fragments, added punctuation,
   corrected mis-heard names — and keeps the untouched transcript. Translating from that
   cleaned text measurably improves English, and the cleaned file can be delivered on its own
   or as a bilingual track.
4. **Translates it.** The transcript text is sent to a translation provider you choose
   (DeepSeek by default). It produces English that reads like sports commentary —
   it fills in the subjects Japanese leaves out and keeps the energy.
5. **Uses the sport's vocabulary.** Each mode has its own style guide and a CSV
   dictionary, so 送りバント becomes *sacrifice bunt* rather than a literal guess.
6. **Makes it readable.** Lines are wrapped to two rows, reading speed is capped,
   overlaps are removed, and tiny fragments are merged.
7. **Checks itself.** A quality report lists leftover Japanese, overlapping cues,
   lines that are too fast to read, and repeated text, with a 0–100 score.
8. **Optionally looks at the video.** If a line depends on what physically happened,
   it can grab a still frame and let a vision model decide. Off unless you turn it on.
9. **Exports.** `.en.srt`, `.en.vtt`, `.en.ass`, the source-language `.ja.srt` / `.zh.srt`
   plus its `.raw.srt`, an optional bilingual `.bilingual.srt`, and the reports.

```mermaid
flowchart TD
    A["Video or audio"] --> B["FFmpeg: audio to WAV"]
    B --> C["Speech model: Japanese or Chinese transcript"]
    S["Or an existing subtitle file"] --> D["Timed source-language lines"]
    C --> D
    G["Sport mode and CSV dictionary"] --> D
    D -. optional .-> K["Cleanup pass: readable source text"]
    K --> E["Translation and rewriting"]
    D --> E
    E --> F["Timing, line wrapping, quality report"]
    E -. flagged lines only .-> V["Optional still-frame check"]
    F --> X["SRT, VTT, ASS and reports"]
    V --> X
```

---

## What to install

Do these in a terminal. The folder in the commands is this project folder.

| Install | Needed for | Command |
|---|---|---|
| **Python 3.10+** | running everything | [python.org](https://www.python.org/downloads/windows/) — tick *Add python.exe to PATH*, then `python --version` |
| **requests** | talking to the translation APIs | `.venv\Scripts\python.exe -m pip install requests`<br>(slow/blocked network: add `-i https://pypi.tuna.tsinghua.edu.cn/simple`) |
| **FFmpeg** | any video or audio input | `winget install --id Gyan.FFmpeg -e`, then `ffmpeg -version` in a new window |
| **faster-whisper** | speech recognition (Japanese and Chinese) | `.venv\Scripts\python.exe -m pip install -r requirements-asr.txt` |
| **Kotoba-Whisper weights** | speech recognition | nothing to do — downloads (~750 MB) on first use |
| **A translation key** | English subtitles | [DeepSeek](https://platform.deepseek.com/api_keys) is the default; put it in `.env` |

Optional, depending on how you work:

| Install | Why you might want it |
|---|---|
| [DeepL API](https://www.deepl.com/pro-api) | a literal first draft before the rewrite (costs extra) |
| [Ollama](https://ollama.com/download) | fully local translation (`qwen3:8b`) and local frame checks (`qwen2.5vl:7b`), no keys |
| [CrispASR](https://github.com/CrispStrobe/CrispASR/releases/latest) | alternative recognisers: ReazonSpeech, Haas-ja, Whisper large-v3 |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | the human review pass — free, and the best of the bunch |

Older orchestrators such as pysubs2, the DeepL Python SDK, and `python-dotenv`
are **not** used: this app reads/writes subtitle files and `.env` itself, so there
is one dependency instead of four.

---

## Start it

Open **Command Prompt** or **PowerShell** in this folder and run:

```bat
cd /d C:\Users\Administrator\Documents\GitHub\Japan_Sports_Subtitler
.venv\Scripts\python.exe -m jss gui --port 7860
```

Then open:

- **http://127.0.0.1:7860/webgui.html** — the workspace: choose a file, sport, workflow, run it
- **http://127.0.0.1:7860/starthere.html** — setup checklist that lists what is still missing

Leave the terminal open; closing it stops the app. `Start.cmd` does the same thing
(create the environment, install `requests`, open the setup page) if you prefer
double-clicking.

`webgui.html` and `starthere.html` in the folder root are **just notices**: opened
directly they explain that the server must run first, and try to find it.

---

## Choose a workflow

| Workflow | Needs | Upside | Downside |
|---|---|---|---|
| **Kotoba-Whisper + DeepSeek** *(start here)* | faster-whisper, DeepSeek key | One model translates and rewrites in one pass; fixes dropped subjects; one key | Every line costs LLM tokens; it can smooth over a literal detail |
| Kotoba-Whisper + DeepL draft + DeepSeek edit | + DeepL key | DeepL pins meaning and terms, DeepSeek fixes flow | Two paid services, roughly double cost |
| Kotoba-Whisper + DeepL only | faster-whisper, DeepL key | Cheap and fast, literal wording | No rewrite: flat machine phrasing, no ambiguity flags |
| Local model (Ollama) | Ollama + a model | No keys, no cost, nothing leaves the PC | Weaker on Japanese jargon; slow on CPU |
| CrispASR Haas-ja + DeepSeek | CrispASR binary, DeepSeek key | Different recogniser; good on clean speech; hotword support | Manual install; strengths unproven on noisy arena audio |
| Custom | your choice | Try anything | No compatibility checks |

Every workflow can additionally be run with the **cleanup pass** switched on. It is a
separate, optional step: the source-language transcript is rewritten into readable
subtitles (fragments merged, punctuation restored, mis-heard names corrected) while the raw
transcript is preserved. English is then translated from the cleaned text. Switch the
translation steps off to get cleaned subtitles in the original language only; leave
**Bilingual file** on to get source and English stacked in one file.

The GUI also lets you swap the translation provider independently:

| Provider | Key variable | Notes |
|---|---|---|
| DeepSeek | `DEEPSEEK_API_KEY` | default; cheap and good at Japanese |
| Claude (Anthropic) | `ANTHROPIC_API_KEY` | via Anthropic's OpenAI-compatible endpoint; set the model, e.g. `claude-sonnet-4-5` |
| OpenAI | `OPENAI_API_KEY` | `gpt-4.1-mini` default in this app |
| Google Gemini | `GEMINI_API_KEY` | long context, strong Japanese |
| OpenRouter | `OPENROUTER_API_KEY` | one key, many models |
| Ollama / LM Studio | none | local servers on `localhost` |
| Custom | `CUSTOM_API_KEY` | any OpenAI-compatible URL; the key is never borrowed from another provider |

### Chinese audio: which model?

Kotoba-Whisper is Japanese-only, so Chinese modes default to **Whisper large-v3** through
faster-whisper: free, robust, but weak on punctuation — which is exactly why the cleanup
pass exists. If you want a Mandarin specialist, install the CrispASR binary and pick
**Dolphin** (dialects and Mandarin code-switching) or **Paraformer** (very fast, clean
broadcast audio). Compare them on one 3-minute clip; Mandarin commentary mixes in English
loanwords, and models differ a lot there.

The GUI refuses to run a Chinese mode with a Japanese-only model; if you force it, the
pre-flight check flags the mismatch.

### Which speech model?

Kotoba-Whisper v2.0 is the default because it is tuned for Japanese TV audio,
which is what sports commentary sounds like. On its own benchmark it beats
Whisper large-v3 on ReazonSpeech data (CER 11.6 vs 14.9) while being about 6x faster;
on clean read speech (JSUT) large-v3 is slightly ahead. If names or timings look
poor, try Haas-ja through CrispASR on the same 3-minute clip and compare by ear.
Cross-vendor benchmark numbers are not comparable, so test on your own show.

---


## Previewing subtitles over the video (offset problems)

The fastest way to catch bad lines and bad timing is to watch the recording with your
exported subtitle file laid on top, then nudge the timing.

| Tool | What it gives you |
|---|---|
| [VLC](https://www.videolan.org/vlc/) | drag the `.srt`/`.vtt` onto the video; `J`/`K` shift the subtitle delay while playing |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | video panel, waveform, **Tools → Shift** for a constant offset, point-and-click sync for drift |
| [Globoplay](https://globoplay.io) | streams a video with an external subtitle track and lets you offset it in the browser |
| [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) | put the SRT on the timeline and judge reading speed against the picture |

If every cue is the same amount early/late, that is a constant offset, not a translation
problem: shift the whole file once rather than re-running the pipeline.

## Subtitle hub

[docs/subtitle-hub.html](docs/subtitle-hub.html) lists the leagues and promotions this project
tracks (NPB, CSL, CBA, NJPW and others) with their typical seasons, whether a dictionary and
subtitle set exist yet, and a place to link the external host that holds the file. It is a plain
static page: open it directly, or link it from your own site. To contribute, add one row and one
link in a pull request — and only link files you have the right to share.

## Dictionaries

Four sport lists ship with the project, plus a shared list per language:

| File | Covers |
|---|---|
| `dictionaries/shared_glossary.csv` | Japanese broadcast and commentary words |
| `dictionaries/baseball_glossary.csv` | pitches, plays, positions, call-ups |
| `dictionaries/wrestling_glossary.csv` | moves, match state, roles |
| `dictionaries/shared_zh_en.csv` | Chinese broadcast and commentary words |
| `dictionaries/football_zh_en.csv` | CSL/AFC football terms |
| `dictionaries/basketball_zh_en.csv` | CBA/NBA terms |

Format, one row per term:

```csv
source,target,notes,priority
大谷翔平,Shohei Ohtani,official spelling,200
```

Your own files go in `dictionaries/private/` (git-ignored) or anywhere outside the repo,
and are added in the GUI under **Glossary → Custom CSV paths** (semicolon separated) or
as `glossary_files` in `config.json`.

Rules that save you time:

- **One sport per file.** Baseball and wrestling share words like 役割 with different meanings.
- **Names come from the club or league**, not from a generic vocabulary list.
- **Priority 200** for verified entries beats the starter lists (100). Unverified candidates
  belong at 50.
- **Specific beats short:** 空振り三振 → *strikeout swinging* is useful; 三振 alone is not enough.
- **Chinese lines are narrower:** the Chinese modes use 18-character lines, because CJK
  glyphs are wide and the reading-speed limit is in characters, not words.

The dictionary is used three ways: to bias the recogniser, to pin the translator's terms,
and as instruction for the rewriting pass. A tried-and-true term stops being a per-show
expense. Approve corrections into a file with:

```bat
.venv\Scripts\python.exe -m jss glossary add dictionaries/my_terms.csv 切り返し "reversal"
```

## Previewing subtitles over the video (offset problems)

The fastest way to catch bad lines and bad timing is to watch the recording with your
exported subtitle file laid on top, then nudge the timing.

| Tool | What it gives you |
|---|---|
| [VLC](https://www.videolan.org/vlc/) | drag the `.srt`/`.vtt` onto the video; `J`/`K` shift the subtitle delay while playing |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | video panel, waveform, **Tools → Shift** for a constant offset, point-and-click sync for drift |
| [Globoplay](https://globoplay.io) | streams a video with an external subtitle track and lets you offset it in the browser |
| [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) | put the SRT on the timeline and judge reading speed against the picture |

If every cue is the same amount early/late, that is a constant offset, not a translation
problem: shift the whole file once rather than re-running the pipeline.

## Subtitle hub

[docs/subtitle-hub.html](docs/subtitle-hub.html) lists the leagues and promotions this project
tracks (NPB, CSL, CBA, NJPW and others) with their typical seasons, whether a dictionary and
subtitle set exist yet, and a place to link the external host that holds the file. It is a plain
static page: open it directly, or link it from your own site. To contribute, add one row and one
link in a pull request — and only link files you have the right to share.

## Dictionaries

The bundled CSVs are starter vocabulary, **not official lists**. They live in
`dictionaries/`:

- `shared_glossary.csv` — commentary and broadcast words
- `baseball_glossary.csv` — pitches, plays, positions, call-ups
- `wrestling_glossary.csv` — moves, match state, roles

Add your own paths in the GUI under **Glossary → Custom CSV paths** (semicolon
separated), or in `config.json` as `glossary_files`. Format:

```csv
source,target,notes,priority
大谷翔平,Shohei Ohtani,official spelling,200
```

Rules that save you time:

- **Names:** take the official romanisation from the club or league, not a generic list.
- **Priority:** your entries at 200 beat the starter files (default 100).
- **Specific beats short:** 空振り三振 → *strikeout swinging* is useful; 三振 alone is not enough.
- **One sport per file:** baseball and wrestling terms collide (役割 words, 技 words).
- **Keep it UTF-8 CSV** and re-run with a fresh work folder after big edits.

The dictionary is used three ways: to bias the speech recogniser, to pin the
translator's terms, and as prompt instructions for the rewriting pass. Approved
corrections can be appended with:

```bat
.venv\Scripts\python.exe -m jss glossary add dictionaries/my_terms.csv 切り返し "reversal"
```

### How these dictionaries were built

Every list in `dictionaries/` follows the same process: harvest candidates from
published bilingual sources, then keep only entries a human verified against a second
source and the way the term is actually used in broadcast.

| Step | What happens |
|---|---|
| 1. Collect | read the published glossary or book, write candidates as `source,target` |
| 2. Verify | check a second independent source, or listen for the term in a real broadcast |
| 3. Normalise | choose one English spelling per concept; put the alternatives in `notes` |
| 4. Rank | `priority 200` for verified names/terms you will defend, `50` for unverified candidates |
| 5. Review | open a pull request that names the source in the `notes` column |

That is why the baseball list contains 150+ entries rather than every word in a dictionary:
each row had to survive verification. It is deliberately conservative — a short correct
dictionary beats a long wrong one, because the translator is instructed to obey it.

### Sources used, by sport

**Baseball (Japanese → English)**

| Source | Status |
|---|---|
| [Mazii — Japanese baseball vocabulary](https://mazii.net/en-US/blog/vocab-japanese-baseball-vocabulary) | candidate harvesting |
| [William W. Kelly, *A Japanese-English glossary of baseball terms*](http://professional.wwkelly.net/ht/glossary/) | cross-checking terminology and usage |
| NPB and club official English pages | official romanisation of players, teams, ballparks |

**Football and basketball (Chinese → English)**

| Source | Status |
|---|---|
| Official CSL / CBA / AFC English-language pages | team, competition and role names |
| Bilingual league media guides and tournament programmes | terminology candidates |
| Broadcast audio itself | final check for what commentators actually say |

Chinese sources for puroresu-style fan glossaries are thinner than Japanese ones; contributions
are explicitly wanted. Add a CSV plus the URL you checked.

### Pro wrestling (Japanese → English) — actively wanted

Puroresu terminology is the weakest part of public reference material: move names are
inconsistent across promotions and fan wikis, and English-language coverage contradicts
itself. The project is explicitly looking for copies of these references to build the
wrestling dictionary properly:

| Reference | Why it matters |
|---|---|
| 『新日本プロレス英語入門』 (NJPW official English primer) | the promotions' own English terminology — the authority for move and role names |
| [プロレス用語一覧 (Japanese Wikipedia)](https://ja.wikipedia.org/wiki/%E3%83%97%E3%83%AD%E3%83%AC%E3%82%B9%E7%94%A8%E8%AA%9E%E4%B8%80%E8%A6%A7) | breadth: every named hold, strike and match type |
| [プロレス用語の解説 — PW Movement](https://pwmovement.web.fc2.com/vocabulary/vocabulary_top.html) | explanations of what each term means in the ring, not just a translation |
| [Puroresu Project](https://www.puroresuproject.com/) | English-language fan terminology as it is actually used |
| Print move encyclopaedias and bilingual event programmes | the entries no website lists |

Covers of these are collected in [pics/](pics/) so contributors can identify which books are
being sought. **If you own one, transcribing even a single chapter into
`dictionaries/wrestling_glossary.csv` is a real contribution** — cite the book and page in
`notes` and mark verified rows `priority 200`.

## Human review

Automation gets structure right, not nuance. Budget one review pass:

| Tool | Use | Cost |
|---|---|---|
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | open the SRT with the video, fix wording, nudge timings; built-in common-error fixes and CPS checks | free |
| [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) | burned-in QC over real footage | free tier |
| [Ollama](https://ollama.com/download) + `qwen2.5vl:7b` | when a line depends on what physically happened, let the model look at the frame | free, local |
| [Stellar](https://www.stellar.tools), [SubtitleNEXT](https://www.subtitlenext.com), [Spot](https://www.spotsoftware.nl), Ooona | what subtitling houses use: QC reports, spotting, style compliance | paid |
| [OmegaT](https://omegat.org) (free) / memoQ / Trados | translation memory and terminology review across episodes | free–paid |

Open `<name>.qc_report.md` first — it lists the exact cues worth your attention,
with timestamps.

---

## Command line

```powershell
.\.venv\Scripts\python.exe -m jss doctor              # what is installed / missing
.\.venv\Scripts\python.exe -m jss run examples/baseball.srt --mode baseball --workflow kotoba_deepseek --out output
.\.venv\Scripts\python.exe -m jss run "D:\match.mp4" --mode pro_wrestling --out output
.\.venv\Scripts\python.exe -m jss glossary lint dictionaries/baseball_glossary.csv
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

macOS / Linux: `python3 -m venv .venv`, `source .venv/bin/activate`,
`pip install -r requirements.txt`, `cp .env.example .env`, then `python -m jss gui`.
Install FFmpeg and the speech engine separately.

---

## Things to know before trusting the output

- Machine translation of fast, overlapping commentary will always have errors. The tool
  narrows the problem; it does not replace review.
- Speaker labels are anonymous; the tool does not identify people.
- Frame checks see still images only, and only when you enable them.
- Cached files in `work/` are reused on purpose. After changing a dictionary or model,
  use a fresh work folder so the cache does not hide the change.
- The local server binds to 127.0.0.1 and rejects other hosts, but it can read files
  on this machine by design. Do not expose the port.

## Publishing

```powershell
git remote add origin YOUR_REPOSITORY_URL
git push -u origin main
```

Never commit `.env`, private dictionaries, recordings, or `work/`.
