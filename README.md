# Japan Sports Subtitler

Make timed Japanese and English subtitles from a Japanese game or match recording. **Baseball** handles innings, counts, pitches and player names; **Pro Wrestling** handles ring names, move calls, near falls and reversals. The sport selects vocabulary and localisation instructions, not a different acoustic model. Runs on your computer in a browser; no web hosting or Node.js required.

## First run on Windows

1. Install [64-bit Python](https://www.python.org/downloads/windows/) (3.10 or later; 3.12 is a straightforward choice). Enable **Add python.exe to PATH**. Extract the project ZIP to a normal writable folder before running anything.
2. For English subtitles, open [DeepSeek API keys](https://platform.deepseek.com/api_keys), create a key with API access/credit, then open PowerShell **in the project folder** and run `Copy-Item .env.example .env` (skip if `.env` exists), then `notepad .env`. Put the value after `DEEPSEEK_API_KEY=` and save. No other key is needed for the default workflow. Never put your key in code or the template.
3. Double-click **[Start.cmd](Start.cmd)**. On first launch it creates `.venv`, installs the Python dependency from [requirements.txt](requirements.txt), and opens the local GUI. Leave the console open. If the browser doesn't open, copy the `http://127.0.0.1:...` address from the console. Do **not** open the HTML directly.
4. **Test translation before installing speech tools:** browse to [examples/baseball.srt](examples/baseball.srt), select **Baseball**, choose **Skip — translate with the LLM** for machine translation, **DeepSeek** for LLM and **Off** for vision. Leave pipeline steps selected and click **Start**. This sample uses two timed Japanese lines and sends text to your provider; it is not an ASR test. Look for `baseball.en.srt` in Results.
5. **For your own audio or video**, add FFmpeg and CrispASR (table below), reopen the launcher, and select a short Japanese MP4, MKV, WAV or MP3. Choose the correct sport and **ReazonSpeech NeMo v2**. The first model download needs internet. Start with a short clip containing a name and a play or move you can check.

## Downloads and credentials

| Tool | When you need it | Get it / verify it |
|---|---|---|
| Python, pip, venv, modern browser | Always | `python --version`; use Edge, Firefox or Chrome. GUI uses Python's built-in HTTP server and local static assets. |
| Requests | Always | Launcher installs it into the private environment; pip resolves certifi, charset-normalizer, idna and urllib3. |
| [FFmpeg + ffprobe](https://ffmpeg.org/download.html) | Audio/video input; not needed to import subtitles | Windows: `winget install --id Gyan.FFmpeg -e`. Open a new terminal, run `ffmpeg -version` and `ffprobe -version`. |
| [CrispASR releases](https://github.com/CrispStrobe/CrispASR/releases/latest) | Default local Japanese speech recognition | Download the Windows x86-64 CPU ZIP (or matching NVIDIA CUDA build). Unzip the **whole** package. Add its executable folder to PATH or put `CRISPASR_EXE=C:\Tools\CrispASR\crispasr.exe` in `.env`. Test the binary with `--version`. Do not pip-install an unrelated package with the same name. |
| [ReazonSpeech NeMo v2](https://huggingface.co/reazon-research/reazonspeech-nemo-v2) | Default model for Japanese recordings | CrispASR resolves the model on first use. It is designed for long-form Japanese, not proven best on your broadcasts. Compare a clip against [Haas-ja](https://github.com/CrispStrobe/CrispASR/blob/main/docs/haas-ja.md) if names or cue boundaries are poor. |
| [DeepSeek](https://api-docs.deepseek.com/) | Default English translation | `DEEPSEEK_API_KEY` in `.env`; the app sends caption text and glossary/context, **not** source media in this mode. The GUI model field can override the provider default. |
| [DeepL API](https://www.deepl.com/pro-api) | Optional draft translation before the bilingual rewrite | Set `DEEPL_API_KEY` and select DeepL. An API account is required, not merely the website translator. This sends text and can upload glossary entries. |
| [Ollama](https://ollama.com/download) | Optional local rewrite or local frame review | Install Ollama and run `ollama pull qwen3:8b` for local text or `ollama pull qwen2.5vl:7b` for vision. Select Ollama in the matching GUI field. No cloud key. Check `ollama list`. Model downloads, disk and memory requirements are separate from the launcher. |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Optional alternative to CrispASR | In the project folder: `.\.venv\Scripts\python.exe -m pip install faster-whisper`; choose its multilingual large-v3 preset. Follow upstream GPU library requirements if using CUDA. Do not install both engines just to start. |
| Other hosted LLMs | Only if selected instead of DeepSeek | [OpenAI](https://platform.openai.com/api-keys): `OPENAI_API_KEY`; [OpenRouter](https://openrouter.ai/keys): `OPENROUTER_API_KEY`; [Gemini](https://aistudio.google.com/apikey): `GEMINI_API_KEY`. For a custom trusted compatible server use its own `CUSTOM_API_KEY`. |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit), Git | Optional | Subtitle Edit is useful for frame-by-frame review. Git is only needed to develop or publish the repository. |

## Model diagram

```mermaid
flowchart TD
    M[Japanese video or audio] --> F[FFmpeg: 16 kHz mono audio]
    F --> A[Local Japanese ASR: ReazonSpeech by default]
    A --> J[Timed Japanese cues]
    I[Existing Japanese SRT / VTT / ASS] --> J
    D[Sport profile + user CSV] --> A
    D --> L
    J --> L[Bilingual localisation: DeepSeek or local Ollama]
    J -. optional .-> T[DeepL draft]
    T --> L
    L --> R[Timing, line breaks and quality checks]
    L -. flagged cues .-> V[Optional frame review: Ollama + original video]
    R --> E[SRT / WebVTT / ASS and review files]
    E --> H[Human review with original recording]
    V --> H
    H -. approved names and terms .-> D
```

## Your custom dictionaries

Store private CSV files outside the checkout or under `dictionaries/private/` (ignored by Git). Enter their full paths under **Glossary → Custom CSV paths**. Save as UTF-8 CSV; `Source,Target` also works. The bundled lists are starter vocabulary, not verified rosters. Give your own entries a higher priority than the starter files (e.g. 200).

```csv
source,target,notes,priority
大谷翔平,Shohei Ohtani,Official spelling,200
```

Keep baseball and wrestling rosters separate. Use names and specific phrases rather than isolated common characters. Check a shout, a quiet stretch, a change of speaker and a name against the recording before processing the full show. A readable subtitle can still say the wrong thing.

## Outputs, troubleshooting and command line

- By default, exports go beside the source. Choose **Output folder** for a separate destination. SRT works with most players; VTT is useful for the browser; ASS carries display styling. Keep your originals and use a separate output folder for each experiment.
- The `work` folder holds intermediate transcription, translation and review data. Treat it as private. If you change a key, restart the launcher. If an old result reappears, use a fresh work folder.
- If `python`, `ffmpeg` or `crispasr` is not recognised, reopen the console after updating PATH. If a GPU build fails, try the CPU build; speed depends on hardware. For a silent track, verify the source actually contains Japanese commentary.
- An HTTP 401/403 usually means the selected provider's key or API access is wrong. A quota error is not an ASR failure. Disable optional services you do not have. For a local-only translation choose Ollama, skip the DeepL draft and leave cloud vision off.
- To run without the launcher on macOS/Linux: `python3 -m venv .venv`, then `source .venv/bin/activate`, `python -m pip install -r requirements.txt`, `cp .env.example .env` (first time only), edit it, then `python -m jss gui`. For media, install FFmpeg and a matching CrispASR binary on PATH.

```powershell
# Windows, from the project folder after first launch:
.\.venv\Scripts\python.exe -m jss doctor
.\.venv\Scripts\python.exe -m jss run examples/baseball.srt --mode baseball --mt none --vision off --out output
.\.venv\Scripts\python.exe -m jss run "D:\Recordings\match.mp4" --mode pro_wrestling --mt none --vision off --out output
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Publishing to GitHub

Create an empty repository under your own GitHub account, choose its visibility, and copy its HTTPS or SSH URL. From this project folder run `git remote add origin YOUR_REPOSITORY_URL`, then `git push -u origin main`. The old `subtitle_env` prototype, virtual environments, private dictionaries, local configuration, media and work products are not part of the intended release. Before pushing, review `git ls-files` for anything private.
