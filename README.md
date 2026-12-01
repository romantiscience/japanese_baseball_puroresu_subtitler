# Japan Sports Subtitler

A tool that turns a Japanese sports recording into English subtitles with correct
timing. It has two sport modes — **baseball** and **pro wrestling** — so the
vocabulary is right instead of generic.

This page explains what it does, what you need to install, and how to start it.
You do the installing; nothing is installed for you.

---

## What it does, step by step

1. **Gets the audio.** FFmpeg takes the sound out of your video and converts it to a
   small mono WAV file.
2. **Writes down the Japanese.** A Japanese speech model (Kotoba-Whisper by default)
   runs on your own PC and produces a Japanese transcript with timestamps.
3. **Translates it.** The transcript text is sent to a translation provider you choose
   (DeepSeek by default). It produces English that reads like sports commentary —
   it fills in the subjects Japanese leaves out and keeps the energy.
4. **Uses the sport's vocabulary.** Each mode has its own style guide and a CSV
   dictionary, so 送りバント becomes *sacrifice bunt* rather than a literal guess.
5. **Makes it readable.** Lines are wrapped to two rows, reading speed is capped,
   overlaps are removed, and tiny fragments are merged.
6. **Checks itself.** A quality report lists leftover Japanese, overlapping cues,
   lines that are too fast to read, and repeated text, with a 0–100 score.
7. **Optionally looks at the video.** If a line depends on what physically happened,
   it can grab a still frame and let a vision model decide. Off unless you turn it on.
8. **Exports.** `.en.srt`, `.en.vtt`, `.en.ass`, plus the Japanese transcript and the
   reports.

```mermaid
flowchart TD
    A[Your video or audio] --> B[FFmpeg → WAV]
    B --> C[Kotoba-Whisper: Japanese transcript]
    S[Or an existing Japanese SRT] --> D[Timed Japanese lines]
    C --> D
    G[Sport mode + your CSV dictionary] --> D
    D --> E[Translation + rewriting<br/>DeepSeek, DeepL, or a local model]
    E --> F[Timing, line wrapping, quality report]
    E -. only flagged lines .-> V[Optional still-frame check]
    F --> X[SRT / VTT / ASS + reports]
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
| **faster-whisper** | the Japanese speech model | `.venv\Scripts\python.exe -m pip install -r requirements-asr.txt` |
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

### Which speech model?

Kotoba-Whisper v2.0 is the default because it is tuned for Japanese TV audio,
which is what sports commentary sounds like. On its own benchmark it beats
Whisper large-v3 on ReazonSpeech data (CER 11.6 vs 14.9) while being about 6x faster;
on clean read speech (JSUT) large-v3 is slightly ahead. If names or timings look
poor, try Haas-ja through CrispASR on the same 3-minute clip and compare by ear.
Cross-vendor benchmark numbers are not comparable, so test on your own show.

---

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

### Building a first dictionary — sources

| Source | What it gives you |
|---|---|
| [Mazii — Japanese baseball vocabulary](https://mazii.net/en-US/blog/vocab-japanese-baseball-vocabulary) | 200+ baseball terms with kana, kanji and English |
| [William W. Kelly, *A Japanese-English glossary of baseball terms*](http://professional.wwkelly.net/ht/glossary/) | the academic reference, including usage that machine translation flattens |
| NPB / club official English pages | official romanisation of players, teams, stadiums |
| Pro-wrestling: official promotion English sites, bilingual event programmes, puroresu glossaries, print move encyclopaedias | move names, ring names, title and faction terms |

Verify every entry against a second source before committing it. Fan wikis are useful
for finding candidates and unreliable as authority.

**Books:** looking for a definitive puroresu lexicon is often disappointing — there is
no widely agreed standard in English, and print glossaries are rarely digitised. If
you find one worth trusting, transcribe it and share it; that is a real contribution.

**Contributing:** add a CSV under `dictionaries/` with a `notes` column naming the
source you checked, mark unverified rows `priority 50`, and open a pull request.

---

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
