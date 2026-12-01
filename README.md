# Japan Sports Subtitler

Turn a Japanese sports recording into timed English subtitles. Two modes know the
vocabulary: **Baseball** (counts, pitch types, innings, roles) and **Pro Wrestling**
(ring names, move calls, near falls, reversals). Everything runs on your own machine.

**New here?** Double-click `Start.cmd` (Python only — it installs the one Python
dependency itself). The console prints two addresses and opens the guided setup page:
**http://127.0.0.1:7860/starthere.html** and the workspace
**http://127.0.0.1:7860/webgui.html**. It walks through each install step, takes
your API key, and checks this machine before you start. The working GUI is at
**/webgui.html** and tells you what is missing instead of failing mid-run.

---

## How it works, in plain language

1. **Listen (optional if you already have a Japanese subtitle file).** FFmpeg pulls a
   clean 16 kHz mono audio track out of your video. A Japanese speech model —
   **Kotoba-Whisper v2.0** by default — listens and writes down the Japanese with
   timestamps. This runs locally; no audio leaves your computer.
2. **Translate.** Your chosen workflow turns Japanese lines into English. The
   recommended one sends the text to **DeepSeek**, which translates and rewrites at
   the same time: it restores the subjects Japanese drops, fixes machine-flat phrasing,
   and keeps the commentary energy. DeepL can be used as a literal draft first.
3. **Know the sport.** Each mode carries a style guide (register, terminology,
   pitfalls, examples) plus a CSV dictionary of sport vocabulary. Both are injected
   into the prompt, so "送りバント" becomes *sacrifice bunt* and "切り返し" becomes
   *reversal*, not a guess.
4. **Make it readable.** A timing engine enforces two-line cues, a character and
   reading-speed limit, minimum duration, gaps, and no overlaps. Long lines are split
   at clause boundaries; tiny fragments are merged.
5. **Check.** A quality pass flags overlaps, unreadable CPS, leftover Japanese,
   repeated hallucination loops, and lines that were never translated, then gives a
   0–100 health score and a Markdown report.
6. **Optionally look at the video.** When a line genuinely depends on what happened
   (which move landed, whether the ball left the park), frames are grabbed at that
   timestamp and a vision model decides. Off by default; entirely optional.
7. **Export.** `.en.srt`, `.en.vtt`, `.en.ass`, an optional Japanese `.ja.srt`, the
   quality report and the ambiguity log. A preview player is built into the GUI.

```mermaid
flowchart TD
    A[Japanese video / audio] --> B[FFmpeg: 16 kHz mono WAV]
    B --> C[Local Japanese ASR<br/>Kotoba-Whisper v2.0]
    S[Japanese SRT / VTT / ASS] --> D[Timed Japanese cues]
    C --> D
    M[Sport mode + your CSV dictionary] --> D
    D --> E[Translation + localisation<br/>DeepSeek, optionally after a DeepL draft]
    E --> F[Timing, line breaks, gap repair]
    E -. flagged lines only .-> G[Optional frame check<br/>Ollama + video]
    F --> H[Quality report]
    G --> H
    H --> I[SRT / VTT / ASS / review files]
    I --> J[Human review against the recording]
    J -. approved terms .-> M
```

---

## Choose a workflow (pick one — the GUI and Start Here page give the same options)

| Workflow | Needs | Why choose it | Honest drawback |
|---|---|---|---|
| **Kotoba-Whisper + DeepSeek** *(recommended)* | faster-whisper, `DEEPSEEK_API_KEY` | One model translates and styles in a single pass, so register and dropped subjects get fixed. One key, one failure point. | The LLM can smooth over a literal detail; every line costs LLM tokens. |
| **Kotoba-Whisper + DeepL draft + DeepSeek edit** *(highest accuracy)* | + `DEEPL_API_KEY` | DeepL pins meaning and glossary terms first; DeepSeek repairs flow against the Japanese. Best when names must be exact. | Two paid services, roughly double cost, and line-by-line DeepL drafts are stilted by nature. |
| **Kotoba-Whisper + DeepL only** *(cheapest)* | faster-whisper, `DEEPL_API_KEY` | Fast, cheap, literal. Fine for dense play-by-play where wording matters more than flow. | No rewrite pass: flat machine phrasing, no ambiguity flags, no vision checks. |
| **Local only (Ollama)** | Ollama + `qwen3:8b` | No keys, no cost, nothing leaves the machine. Good for sensitive or offline work. | Local 8B quality on Japanese jargon is well below DeepSeek; slow on CPU. |
| **CrispASR Haas-ja + DeepSeek** *(alternative ASR)* | CrispASR binary, DeepSeek key | Different recogniser with hotword biasing for names; strongest reported CER on clean Japanese benchmarks. | Needs a manual binary on PATH, and its benchmark lead is unproven under crowd noise. |
| **Custom** | whatever you choose | Compare models, try new providers, reproduce a setup. | Nothing is checked for you. |

Speech-recognition choices, with what they are actually good at:

| Recogniser | Where it wins | Where it loses |
|---|---|---|
| **Kotoba-Whisper v2.0** *(default)* | Japanese TV-style audio (ReazonSpeech CER 11.6 vs 14.9 for large-v3), 6.3× faster than large-v3, installs with one pip command. | Slightly behind large-v3 on clean read speech (JSUT 8.4 vs 7.1). |
| CrispASR ReazonSpeech NeMo v2 | TV-trained, different error profile — worth A/B testing one clip. | Extra binary to install. |
| CrispASR Haas-ja v1.0 | Clean-speech accuracy, hotword biasing. | Unproven on noisy arena audio. |
| faster-whisper large-v3 | Baseline for mixed-language audio. | Weaker on Japanese broadcast speech. |

> Benchmarks across model cards use different test sets, so do not compare
> Kotoba-Whisper's numbers with Haas-ja's directly. Decide on a 3-minute clip of
> your own show.

---

## What you must install, what is optional, what is recommended

| Item | Status | Notes |
|---|---|---|
| Python 3.10+, this repo, `Start.cmd` | **Required** | Creates a private `.venv` and starts the local server. |
| `requests` (from `requirements.txt`) | **Required** | Installed by the launcher. |
| [FFmpeg + ffprobe](https://ffmpeg.org/download.html) | **Required for video/audio** | `winget install --id Gyan.FFmpeg -e`; not needed if you only import a subtitle file. |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`requirements-asr.txt`) | **Recommended** | Runs Kotoba-Whisper locally. `pip install -r requirements-asr.txt`. |
| [Kotoba-Whisper v2.0 faster weights](https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0-faster) | **Recommended** | Downloads automatically on first recognition (~750 MB). |
| [DeepSeek API key](https://platform.deepseek.com/api_keys) | **Recommended** | Default translation; text only, never your media. |
| [DeepL API](https://www.deepl.com/pro-api) | Optional | Only for the draft-then-edit and cheap workflows. A paid API account, not the website translator. |
| [CrispASR](https://github.com/CrispStrobe/CrispASR/releases/latest) | Optional | Alternative recognisers (ReazonSpeech, Haas-ja, large-v3). Put `crispasr` on PATH or set `CRISPASR_EXE` in `.env`. |
| [Ollama](https://ollama.com/download) + `qwen3:8b` / `qwen2.5vl:7b` | Optional | Local translation, and local frame review. |
| OpenAI / OpenRouter / Gemini / custom endpoint | Optional | Only if you switch the provider; each key has its own variable. |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | Optional | Best way to review cue by cue against the video. |

Full install detail lives in the Start Here page and in `.env.example`.

---

## First run, step by step (Windows)

1. Install **Python 3.10+** with "Add python.exe to PATH" ticked. Extract this folder
   somewhere writable. Double-click **`Start.cmd`**; leave the console open.
2. In the browser, open **`/starthere.html`**: paste your DeepSeek key, run the setup
   check, then open **`/webgui.html`**.
3. Prove the translation path with the bundled sample — Browse → `examples/baseball.srt`,
   mode **Baseball**, workflow **Kotoba-Whisper + DeepSeek**, **Start**. You should get
   `baseball.en.srt` in Results without installing FFmpeg or any speech model.
4. For your own recording, add FFmpeg and `faster-whisper`, reopen `Start.cmd`, then
   choose a **short** Japanese clip (2–3 minutes) with a name and a play you can verify.
5. Only then process a full show. Review the exported files against the recording,
   skip the lines the quality report flags, and add confirmed terms to your dictionary.

Command line equivalents:

```powershell
.\.venv\Scripts\python.exe -m jss doctor          # environment report
.\.venv\Scripts\python.exe -m jss run examples/baseball.srt --mode baseball --workflow kotoba_deepseek --out output
.\.venv\Scripts\python.exe -m jss run "D:\Recordings\match.mp4" --mode pro_wrestling --out output
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

On macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`,
then `python -m jss gui`. Install FFmpeg and the ASR engine separately.

---

## Your dictionaries

The bundled CSVs are starter vocabulary, **not verified rosters**. Private files
belong outside the repo or in `dictionaries/private/` (git-ignored). Give your own
entries priority 200 so they beat the starter terms:

```csv
source,target,notes,priority
大谷翔平,Shohei Ohtani,Official spelling,200
```

Add paths under **Glossary → Custom CSV paths** in the GUI (semicolon-separated)
or `glossary_files` in `config.json`. Keep baseball and wrestling files separate,
and prefer full names and specific phrases over isolated common characters.

The glossary feeds back into three places: ASR hotword biasing, the translator, and
the LLM prompt. Approved vision corrections can be appended with
`python -m jss glossary add <csv> <jp> <en>`.

---

## Limits worth knowing

- Machine translation of fast, overlapping commentary will always contain errors.
  The tool reduces them; it does not replace a human pass.
- Speaker turns (and diarization) are anonymous labels, not identities.
- Vision checks only see still frames at flagged moments, and only when enabled.
- Cached intermediates in `work/` mean editing a line there can desync later steps —
  use a fresh work folder when experimenting.
- The local server binds to 127.0.0.1 and refuses other hosts. It can read files on
  this machine by design; do not expose the port.

## Publishing

From this folder, after reviewing `git ls-files` for anything private:

```powershell
git remote add origin YOUR_REPOSITORY_URL
git push -u origin main
```

The `webgui.html` and `starthere.html` files in the repository root are launchers only:
opened directly, they look for a running local server and tell you to start `Start.cmd`.
The real pages are served from `jss/gui/web/` at `/webgui.html` and `/starthere.html`.

Do not commit `.env`, private dictionaries, recordings, or work products.
