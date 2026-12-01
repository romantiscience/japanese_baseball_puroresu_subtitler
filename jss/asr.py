"""Speech recognition: Japanese ASR through CrispASR, faster-whisper, or an SRT.

CrispASR is the recommended engine. It is a single C++ binary with no Python
stack, and it ships the two best open Japanese recognisers:

* **ReazonSpeech NeMo v2** (`--backend reazonspeech`) — 619M params, trained on
  Japanese TV/YouTube audio. This is the model that survives overlapping
  commentary, crowd noise and music beds, which is exactly the sports case.
* **Haas-ja v1.0** (`--backend haas`) — best published CER on clean Japanese
  (FLEURS 3.7%, JSUT 5.3%). Cleaner on studio interviews, weaker in noise.

faster-whisper (large-v3) is the pip-only fallback for anyone who cannot drop a
binary on PATH. It is noticeably worse than ReazonSpeech on Japanese broadcast
audio but works everywhere.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .config import Settings
from .proc import Cancelled, LogBus, StepFailed, find_tool, run
from .subtitles import Cue, load_subtitles, normalize_whitespace, write_srt


@dataclass
class EnginePreset:
    id: str
    engine: str
    backend: str
    model: str
    label: str
    quality: str
    speed: str
    notes: str


#: Presets shown in the GUI. `engine` + `backend` + `model` map onto CLI flags.
ASR_PRESETS: list[EnginePreset] = [
    EnginePreset(
        id="kotoba-whisper",
        engine="faster-whisper",
        backend="whisper",
        model="kotoba-tech/kotoba-whisper-v2.0-faster",
        label="Kotoba-Whisper v2.0 (recommended)",
        quality="Best on Japanese TV-style audio (ReazonSpeech CER 11.6 vs 14.9 for large-v3)",
        speed="6.3x faster than large-v3 (~756M params)",
        notes=(
            "A Japanese-distilled Whisper-large-v3 from Kotoba Technologies, trained on "
            "7.2M ReazonSpeech TV clips. It wins on exactly the material sports "
            "broadcasts resemble (studio/TV Japanese with background noise); on clean "
            "read speech such as JSUT it is slightly behind large-v3. Installs with "
            "`pip install faster-whisper`; weights download on first run."
        ),
    ),
    EnginePreset(
        id="kotoba-whisper-ggml",
        engine="crispasr",
        backend="whisper",
        model="kotoba-whisper-v2.0",
        label="Kotoba-Whisper v2.0 via CrispASR (no pip)",
        quality="Same model, different runtime",
        speed="Fast on GPU, slower on CPU",
        notes=(
            "Use when you already run CrispASR and do not want a Python ML stack. "
            "Point --asr-model at the ggml weight from the kotoba-whisper repo."
        ),
    ),
    EnginePreset(
        id="reazonspeech-v2",
        engine="crispasr",
        backend="reazonspeech",
        model="auto",
        label="ReazonSpeech NeMo v2 (CrispASR)",
        quality="Strong on noisy broadcast audio",
        speed="Fast on GPU",
        notes=(
            "619M-parameter FastConformer trained on Japanese TV/YouTube audio. A "
            "different architecture from Whisper, so it makes different mistakes — "
            "worth A/B testing one clip against Kotoba-Whisper."
        ),
    ),
    EnginePreset(
        id="haas-ja",
        engine="crispasr",
        backend="haas",
        model="auto",
        label="Haas-ja v1.0 (CrispASR)",
        quality="Best reported CER on clean Japanese benchmarks",
        speed="Fast on GPU",
        notes=(
            "third-intelligence's FastConformer+TDT model; supports hotword biasing for "
            "names. Benchmarks are clean speech, so treat its lead as unproven on "
            "crowd noise."
        ),
    ),
    EnginePreset(
        id="faster-whisper-large-v3",
        engine="faster-whisper",
        backend="whisper",
        model="large-v3",
        label="Whisper large-v3 (faster-whisper)",
        quality="General baseline; weaker on Japanese TV audio",
        speed="~1.5 GB, slower than Kotoba",
        notes="Useful for comparison, or for mixed-language audio that is not only Japanese.",
    ),
    EnginePreset(
        id="whisper-large-v3-zh",
        engine="faster-whisper",
        backend="whisper",
        model="large-v3",
        label="Whisper large-v3 (Chinese, no pip extras)",
        quality="Solid Mandarin; mixed with English loans, no native punctuation",
        speed="~1.5 GB; slower than Kotoba",
        notes=(
            "The simplest free option for Chinese. Use it when Kotoba-Whisper (Japanese "
            "only) is not applicable. Punctuation is weak, so run the cleanup pass."
        ),
    ),
    EnginePreset(
        id="crispasr-dolphin-zh",
        engine="crispasr",
        backend="dolphin",
        model="auto",
        label="CrispASR Dolphin (Mandarin + dialects, punctuation)",
        quality="Mandarin/dialect specialist with punctuation",
        speed="Fast on GPU",
        notes=(
            "Alibaba-style Mandarin model via CrispASR; handles dialect and Mandarin "
            "code-switching better than Whisper. Needs the CrispASR binary on PATH."
        ),
    ),
    EnginePreset(
        id="crispasr-paraformer-zh",
        engine="crispasr",
        backend="paraformer",
        model="auto",
        label="CrispASR Paraformer (Mandarin, fast)",
        quality="Fast Mandarin recogniser, good on clean broadcast audio",
        speed="Very fast on GPU",
        notes=(
            "FunASR-family Paraformer. Compare with Whisper large-v3 on one clip: "
            "Paraformer tends to be quicker, Whisper more robust to noise."
        ),
    ),
    EnginePreset(
        id="existing-srt",
        engine="existing-srt",
        backend="",
        model="",
        label="I already have a Japanese .srt",
        quality="Whatever you supply",
        speed="Instant",
        notes="Point 'Source' at a .srt/.vtt/.ass file and skip recognition.",
    ),
]


LANGUAGE_LABELS = {"ja": "Japanese", "zh": "Chinese"}


def resolve_language(settings, mode: dict | None = None) -> str:
    """Explicit setting wins; otherwise the sport mode decides (ja default)."""
    lang = (getattr(settings, "asr_language", "") or "").strip().lower()
    if lang in ("ja", "zh"):
        return lang
    if mode:
        return str(mode.get("language", "ja") or "ja").lower()
    return "ja"


def preset_by_id(preset_id: str) -> EnginePreset:
    for preset in ASR_PRESETS:
        if preset.id == preset_id:
            return preset
    return ASR_PRESETS[0]


def resolve_preset(settings: Settings) -> EnginePreset:
    """Pick a preset from the settings, tolerating hand-edited configs."""
    if settings.asr_engine == "existing-srt":
        return preset_by_id("existing-srt")
    # 1. Exact model match wins: it is the most specific thing the user chose.
    for preset in ASR_PRESETS:
        if preset.model and preset.model == settings.asr_model:
            return preset
    # 2. Same engine + backend, with a default/blank model.
    for preset in ASR_PRESETS:
        if (
            preset.engine == settings.asr_engine
            and preset.backend == settings.asr_backend
            and settings.asr_model in ("", "auto", None)
        ):
            return preset
    # 3. Same engine only (e.g. custom faster-whisper model id).
    for preset in ASR_PRESETS:
        if preset.engine == settings.asr_engine and preset.backend == settings.asr_backend:
            return preset
    return ASR_PRESETS[0]


# ---------------------------------------------------------------------------
# Output cleanup
# ---------------------------------------------------------------------------

_FILLER_ONLY = re.compile(r"^[、。,.!?！？…\s\-ー~〜♪]+$")


def sanitize_cues(cues: Sequence[Cue], *, max_chars: int = 34) -> list[Cue]:
    """Make raw ASR cues subtitle-shaped.

    * collapse internal line breaks (ASR line wrapping is meaningless)
    * drop punctuation-only / empty cues
    * merge cues that are too short to read into their neighbour
    * cap insane durations
    """
    cleaned: list[Cue] = []
    for cue in cues:
        text = normalize_whitespace(cue.text.replace("\n", " "))
        text = text.replace("  ", " ")
        if not text or _FILLER_ONLY.match(text):
            continue
        if cue.end <= cue.start:
            continue
        cue.text = text
        cue.source = "asr"
        cleaned.append(cue)

    cleaned.sort(key=lambda c: (c.start, c.end))

    merged: list[Cue] = []
    for cue in cleaned:
        if merged:
            prev = merged[-1]
            gap = cue.start - prev.end
            short_prev = len(prev.text) <= 3 and not prev.text.endswith(("!", "！", "?", "？"))
            short_prev = short_prev or len(prev.text) <= 2
            if gap <= 320 and short_prev and len(prev.text) + len(cue.text) <= max_chars * 2:
                prev.text = (prev.text + cue.text).strip()
                prev.end = max(prev.end, cue.end)
                continue
        merged.append(Cue(start=cue.start, end=cue.end, text=cue.text, source="asr"))

    for i, cue in enumerate(merged, start=1):
        cue.index = i
        if cue.end - cue.start > 12_000:
            cue.end = cue.start + 12_000
    return merged


# ---------------------------------------------------------------------------
# CrispASR
# ---------------------------------------------------------------------------

_CRISPASR_HINTS = (
    "CrispASR was not found on PATH.\n"
    "Download the Windows CUDA zip from "
    "https://github.com/CrispStrobe/CrispASR/releases/latest , unzip it, and "
    "either put crispasr.exe on PATH or set CRISPASR_EXE to its full path.\n"
    "No GPU? Take the `-cpu` zip. Prefer pip only? Set the engine to "
    "'faster-whisper'."
)


def find_crispasr() -> str | None:
    import os

    env = os.environ.get("CRISPASR_EXE", "").strip()
    if env and Path(env).exists():
        return env
    return find_tool("crispasr")


def _build_crispasr_cmd(
    exe: str,
    preset: EnginePreset,
    audio: str | Path,
    out_base: Path,
    hotwords: Sequence[str],
    settings: Settings,
    language: str = "ja",
) -> list[str]:
    cmd = [exe]
    if preset.backend:
        cmd += ["--backend", preset.backend]
    cmd += ["-m", preset.model or "auto", "-f", str(audio)]
    cmd += ["-l", language, "-osrt", "-of", str(out_base)]
    # Keep raw segments long; the post-edit step owns line breaks and timing.
    cmd += ["-ml", "0"]
    if preset.backend == "haas":
        # Haas-ja uses its own long-form recipe; VAD hurts recall there.
        cmd += ["-sp"]
    else:
        cmd += ["--vad", "-sp"]
    if hotwords:
        cmd += ["--hotwords", ",".join(hotwords)]
    if preset.backend == "whisper":
        cmd += ["-sns", "-nth", "0.7"]
    if settings.diarize:
        cmd += ["--diarize-speakers"]
    if settings.asr_extra_args:
        import shlex

        cmd += shlex.split(settings.asr_extra_args, posix=False)
    return cmd


def _run_crispasr(
    settings: Settings,
    preset: EnginePreset,
    audio: Path,
    out_dir: Path,
    hotwords: Sequence[str],
    log: LogBus,
    cancel,
    mode: dict | None = None,
) -> Path:
    exe = find_crispasr()
    if not exe:
        raise StepFailed(_CRISPASR_HINTS)
    out_base = out_dir / "asr_ja"
    expected = out_base.with_suffix(".srt")
    if expected.exists():
        expected.unlink()
    language = "ja" if preset.backend == "haas" else resolve_language(settings, mode)
    cmd = _build_crispasr_cmd(exe, preset, audio, out_base, hotwords, settings, language)
    log.info(f"Engine: CrispASR / {preset.backend} / {preset.model}")
    run(cmd, log, cancel=cancel, timeout=6 * 3600, check=False)

    candidates = [expected, audio.with_suffix(".srt"), Path(str(out_base) + ".srt")]
    for cand in candidates:
        if cand.exists() and cand.stat().st_size > 0:
            if cand != expected:
                shutil.copyfile(cand, expected)
            return expected
    raise StepFailed(
        "CrispASR produced no subtitle file. Re-run with the log open — the usual "
        "causes are a missing CUDA runtime DLL, an unreadable model download, or "
        "an audio track that is silent (check the source has audio!)."
    )


# ---------------------------------------------------------------------------
# faster-whisper
# ---------------------------------------------------------------------------


def _run_faster_whisper(
    settings: Settings,
    preset: EnginePreset,
    audio: Path,
    out_dir: Path,
    hotwords: Sequence[str],
    log: LogBus,
    cancel,
    mode: dict | None = None,
) -> Path:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise StepFailed(
            "faster-whisper is not installed. Run:\n"
            "  pip install faster-whisper\n"
            "or switch the engine back to CrispASR."
        ) from exc

    model_name = preset.model or settings.asr_model or "large-v3"
    is_kotoba = "kotoba" in model_name.lower()
    size_note = "~750 MB for Kotoba-Whisper" if is_kotoba else "~3 GB for large-v3"
    log.info(f"Engine: faster-whisper / {model_name} (first run downloads {size_note})")
    device = "cuda" if _cuda_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    log.info(f"Device: {device} ({compute_type})")
    if device == "cpu" and is_kotoba:
        log.warn(
            "Running Kotoba-Whisper on CPU. It works, but a one-hour show can take "
            "longer than the broadcast itself."
        )

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    language = resolve_language(settings, None)
    # Kotoba-Whisper only knows Japanese; other models follow the mode's language.
    if "kotoba" not in model_name.lower():
        language = resolve_language(settings, mode)
    else:
        language = "ja"
    seed = {
        "ja": "以下は日本語のスポーツ実況です。",
        "zh": "以下是中国体育比赛解说。",
    }.get(language, "")
    prompt = seed + (" " + "、".join(hotwords[:60]) if hotwords else "")
    segments, info = model.transcribe(
        str(audio),
        language=language,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
        condition_on_previous_text=False,
        initial_prompt=prompt,
        word_timestamps=False,
    )
    cues: list[Cue] = []
    for seg in segments:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled by user.")
        text = (seg.text or "").strip()
        if not text:
            continue
        cues.append(
            Cue(start=int(seg.start * 1000), end=int(seg.end * 1000), text=text, source="asr")
        )
        if len(cues) % 50 == 0:
            log.info(f"  … {len(cues)} segments transcribed")

    out_srt = out_dir / "asr_ja.srt"
    write_srt(cues, out_srt)
    log.ok(f"Transcribed {len(cues)} segments (language {info.language} @ {info.language_probability:.2f})")
    return out_srt


def _cuda_available() -> bool:
    try:
        import ctranslate2  # type: ignore

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def transcribe(
    settings: Settings,
    audio: Path,
    out_dir: Path,
    hotwords: Sequence[str],
    log: LogBus,
    cancel=None,
    mode: dict | None = None,
) -> tuple[list[Cue], Path]:
    """Run the configured ASR engine and return cleaned cues plus the raw SRT."""
    preset = resolve_preset(settings)
    out_dir.mkdir(parents=True, exist_ok=True)

    if preset.engine == "existing-srt":
        source = Path(settings.source)
        raw = out_dir / "asr_ja.srt"
        cues = load_subtitles(source)
        write_srt(cues, raw)
        log.ok(f"Loaded {len(cues)} existing cues from {source.name}")
        return cues, raw  # Imported boundaries and authored line breaks are authoritative.

    if preset.engine == "faster-whisper":
        raw = _run_faster_whisper(settings, preset, audio, out_dir, hotwords, log, cancel, mode)
    else:
        raw = _run_crispasr(settings, preset, audio, out_dir, hotwords, log, cancel, mode)

    cues = load_subtitles(raw)
    log.ok(f"Recognised {len(cues)} Japanese cues")
    cleaned = sanitize_cues(cues, max_chars=settings.max_chars_line)
    if len(cleaned) != len(cues):
        log.info(f"Normalised to {len(cleaned)} cues (merged fragments / dropped noise)")
    return cleaned, raw


def word_level_file(out_dir: Path) -> Path | None:
    """CrispASR can write -ojf JSON with word timings; expose it if present."""
    for name in ("asr_ja.json",):
        path = out_dir / name
        if path.exists():
            return path
    return None