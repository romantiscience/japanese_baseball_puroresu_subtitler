"""Configuration: .env loading, project settings, and sport-mode profiles."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MODES_DIR = Path(__file__).resolve().parent / "modes"
DICTIONARIES_DIR = REPO_ROOT / "dictionaries"
DEFAULT_WORK_DIR = REPO_ROOT / "work"
CONFIG_FILE = REPO_ROOT / "config.json"


# ---------------------------------------------------------------------------
# .env handling (no python-dotenv dependency)
# ---------------------------------------------------------------------------

ENV_VARS = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "custom": "CUSTOM_API_KEY",
    "deepl": "DEEPL_API_KEY",
    "ollama": "OLLAMA_HOST",
}


def load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Read KEY=VALUE pairs from .env and export them into os.environ.

    Existing environment variables always win, so a value set in the shell or
    in the system environment is never clobbered by the file.
    """
    path = path or (REPO_ROOT / ".env")
    found: dict[str, str] = {}
    if not path.exists():
        return found
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        found[key] = value
        os.environ.setdefault(key, value)
    return found


def get_secret(name: str, default: str = "") -> str:
    """Look up a secret by logical name (e.g. 'deepseek') or raw env name."""
    env_name = ENV_VARS.get(name.lower(), name)
    return os.environ.get(env_name, default).strip()


def mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}…{secret[-4:]}"


# ---------------------------------------------------------------------------
# Sport modes
# ---------------------------------------------------------------------------

MODE_LABELS = {
    "baseball": "Baseball (野球)",
    "pro_wrestling": "Pro Wrestling (プロレス)",
    "generic": "Generic Japanese (fallback)",
}


def list_modes() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(MODES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append(
            {
                "id": data.get("id", path.stem),
                "label": data.get("label", path.stem),
                "language": data.get("language", "ja"),
                "blurb": data.get("blurb", ""),
                "glossary": data.get("glossary", []),
                "timing": data.get("timing", {}),
            }
        )
    return out


def load_mode(mode_id: str) -> dict[str, Any]:
    path = MODES_DIR / f"{mode_id}.json"
    if not path.exists():
        raise FileNotFoundError(
            f"Unknown sport mode {mode_id!r}. Available: "
            + ", ".join(p.stem for p in MODES_DIR.glob("*.json"))
        )
    return json.loads(path.read_text(encoding="utf-8"))


def default_mode() -> str:
    return os.environ.get("JSS_MODE", "baseball").strip() or "baseball"


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass
class Settings:
    """Everything the GUI can change. Serialised to config.json."""

    # --- input / output -----------------------------------------------------
    source: str = ""                 # video or audio file
    mode: str = "baseball"           # see jss/modes/*.json
    out_dir: str = ""                # empty -> next to the source
    work_dir: str = ""               # empty -> work/<source-stem>
    output_stem: str = ""            # empty -> <source-stem>

    # --- engines ------------------------------------------------------------
    workflow: str = "kotoba_deepseek"  # see WORKFLOWS below
    asr_engine: str = "faster-whisper"  # faster-whisper | crispasr | existing-srt
    asr_model: str = "kotoba-tech/kotoba-whisper-v2.0-faster"
    asr_backend: str = "whisper"     # crispasr --backend value
    asr_language: str = ""           # empty -> the sport mode's language (ja / zh)
    asr_extra_args: str = ""         # raw passthrough
    hotwords: str = ""               # comma separated names/terms
    diarize: bool = False            # tag anonymous speaker turns

    mt_provider: str = "none"       # deepl | llm | none
    deepl_formality: str = "prefer_more"

    llm_provider: str = "deepseek"   # key into PROVIDER_PRESETS
    llm_base_url: str = ""
    llm_model: str = ""
    llm_temperature: float = 0.3
    llm_chunk_lines: int = 40
    llm_context_lines: int = 6
    llm_workers: int = 3

    vision_provider: str = "off"  # ollama | openai | off
    vision_model: str = "qwen2.5vl:7b"
    vision_max_checks: int = 24

    # --- timing / style -----------------------------------------------------
    max_chars_line: int = 42
    max_lines: int = 2
    max_cps: float = 17.0
    min_duration_ms: int = 833
    max_duration_ms: int = 7000
    min_gap_ms: int = 40
    extend_factor: float = 1.15
    min_cue_chars: int = 8           # shorter cues get merged with a neighbour
    cleanup_pass: bool = False       # make the source-language transcript readable first
    deliver_source: bool = True      # export the cleaned original-language subtitles too
    bilingual: bool = False          # stack source language above English
    bilingual_order: str = "en_top"  # en_top | src_top
    snap_frame: float = 0.0          # e.g. 23.976; 0 = off

    # --- run control --------------------------------------------------------
    steps: list[str] = field(default_factory=list)  # empty -> all enabled steps
    force: bool = False              # ignore cached artefacts
    keep_work: bool = True

    # --- misc ---------------------------------------------------------------
    glossary_files: list[str] = field(default_factory=list)  # extra CSVs
    open_browser: bool = True

    def copy(self) -> "Settings":
        return Settings(**asdict(self))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**clean)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # -- derived paths ------------------------------------------------------
    def resolved_source(self) -> Path:
        if not self.source:
            raise ValueError("No source video/audio file selected.")
        return Path(self.source).expanduser().resolve()

    def resolved_out_dir(self) -> Path:
        if self.out_dir:
            return Path(self.out_dir).expanduser().resolve()
        return self.resolved_source().parent

    def resolved_work_dir(self) -> Path:
        if self.work_dir:
            return Path(self.work_dir).expanduser().resolve()
        return (DEFAULT_WORK_DIR / self.resolved_source().stem).resolve()

    def resolved_stem(self) -> str:
        return self.output_stem or self.resolved_source().stem


def load_settings(path: Path | None = None) -> Settings:
    path = path or CONFIG_FILE
    if not path.exists():
        return Settings(mode=default_mode())
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return Settings(mode=default_mode())
    return Settings.from_dict(data)


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    path = path or CONFIG_FILE
    path.write_text(
        json.dumps(settings.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return path


#: Pipeline recipes. `steps` empty means "all enabled steps"; the copy in each
#: workflow is what it actually needs. Drawbacks are shown verbatim in the GUI
#: and Start Here page — they are the honest cost of each choice.
WORKFLOWS: dict[str, dict[str, Any]] = {
    "kotoba_deepseek": {
        "label": "Kotoba-Whisper + DeepSeek (recommended)",
        "summary": "Local Japanese speech recognition, then one model translates "
                   "and localises in the same pass.",
        "why": "DeepSeek reads the Japanese and writes English in one step, so it "
               "can restore dropped subjects and keep commentary register. Only one "
               "paid API, one key, one failure point.",
        "drawbacks": [
            "One model does translation and style: on very dense terminology it can "
            "smooth over a literal detail instead of translating it.",
            "Large shows cost more per minute than DeepL-only, because every line is "
            "sent to the LLM.",
        ],
        "requires": ["faster-whisper installed", "DEEPSEEK_API_KEY"],
        "settings": {
            "asr_engine": "faster-whisper",
            "asr_model": "kotoba-tech/kotoba-whisper-v2.0-faster",
            "asr_backend": "whisper",
            "mt_provider": "none",
            "llm_provider": "deepseek",
        },
        "steps": [],
    },
    "kotoba_deepl_deepseek": {
        "label": "Kotoba-Whisper + DeepL draft + DeepSeek edit (highest accuracy)",
        "summary": "DeepL translates line by line with your glossary, then DeepSeek "
                   "rewrites it against the Japanese original.",
        "why": "The draft pins literal meaning and terminology; the LLM only fixes "
               "register, subjects and ambiguity. Best when names and move names "
               "must be exact.",
        "drawbacks": [
            "Two paid services and two failure points; roughly double the per-minute "
            "cost of the single-model workflow.",
            "DeepL does not see the surrounding lines, so its draft can be stilted — "
            "which is exactly what the second pass has to fix.",
        ],
        "requires": ["faster-whisper installed", "DEEPL_API_KEY", "DEEPSEEK_API_KEY"],
        "settings": {
            "asr_engine": "faster-whisper",
            "asr_model": "kotoba-tech/kotoba-whisper-v2.0-faster",
            "asr_backend": "whisper",
            "mt_provider": "deepl",
            "llm_provider": "deepseek",
        },
        "steps": [],
    },
    "kotoba_deepl_only": {
        "label": "Kotoba-Whisper + DeepL only (cheapest)",
        "summary": "Machine translation with your glossary, no LLM rewrite pass.",
        "why": "Fastest and cheapest path that still produces usable subtitles. Fine "
               "for data-heavy play-by-play where literal accuracy matters more than "
               "flow.",
        "drawbacks": [
            "No bilingual rewrite: dropped subjects stay dropped and lines read like "
            "machine translation.",
            "Ambiguity flags and vision checks are unavailable, because nothing "
            "reviews the result.",
        ],
        "requires": ["faster-whisper installed", "DEEPL_API_KEY"],
        "settings": {
            "asr_engine": "faster-whisper",
            "asr_model": "kotoba-tech/kotoba-whisper-v2.0-faster",
            "asr_backend": "whisper",
            "mt_provider": "deepl",
            "vision_provider": "off",
        },
        "steps": ["audio", "asr", "mt", "postedit", "qc", "export"],
    },
    "cleanup_only": {
        "label": "Clean the original transcript only (no English)",
        "summary": "Transcribe, then rewrite the Japanese/Chinese into readable subtitles "
                   "in its own language. No translation step.",
        "why": "Useful when the audience reads the source language, when you want a clean "
               "bilingual base, or when you are preparing a translation later.",
        "drawbacks": [
            "No English output at all.",
            "Burns LLM tokens on a pass you may not need if you are translating anyway.",
        ],
        "requires": ["faster-whisper installed", "a language model for cleanup"],
        "settings": {"cleanup_pass": True, "mt_provider": "none", "llm_provider": "deepseek"},
        "steps": ["audio", "asr", "cleanup", "postedit", "qc", "export"],
    },
    "kotoba_ollama": {
        "label": "Kotoba-Whisper + local model (no cloud)",
        "summary": "Speech recognition and translation both run on this machine via "
                   "Ollama.",
        "why": "Nothing leaves the computer: no API keys, no per-minute cost. Good for "
               "sensitive material or offline work.",
        "drawbacks": [
            "Quality depends entirely on the local model; an 8B model is noticeably "
            "weaker than DeepSeek on Japanese sports jargon.",
            "Slow on CPU, and a multi-hour show needs a lot of time and memory.",
        ],
        "requires": ["faster-whisper installed", "Ollama running", "ollama pull qwen3:8b"],
        "settings": {
            "asr_engine": "faster-whisper",
            "asr_model": "kotoba-tech/kotoba-whisper-v2.0-faster",
            "asr_backend": "whisper",
            "mt_provider": "none",
            "llm_provider": "ollama",
        },
        "steps": [],
    },
    "crispasr_haas_deepseek": {
        "label": "CrispASR Haas-ja + DeepSeek (alternative)",
        "summary": "Different local recogniser (Haas-ja v1.0) with the recommended "
                   "DeepSeek translation pass.",
        "why": "Haas-ja reports the best CER on clean Japanese benchmarks and supports "
               "hotword biasing, which helps with player and wrestler names.",
        "drawbacks": [
            "Needs the separate CrispASR binary on PATH instead of a pip install.",
            "Reported gains are on clean speech; under crowd noise and music it is not "
            "proven better than Kotoba-Whisper.",
        ],
        "requires": ["CrispASR binary", "DEEPSEEK_API_KEY"],
        "settings": {
            "asr_engine": "crispasr",
            "asr_backend": "haas",
            "asr_model": "auto",
            "mt_provider": "none",
            "llm_provider": "deepseek",
        },
        "steps": [],
    },
    "custom": {
        "label": "Custom (set every option yourself)",
        "summary": "No preset: choose the recogniser, translation providers and steps "
                   "individually.",
        "why": "For mixing providers, testing a new model, or reproducing a specific "
               "setup.",
        "drawbacks": [
            "Nothing is pre-checked for you; incompatible combinations are possible "
            "and will fail at run time.",
        ],
        "requires": [],
        "settings": {},
        "steps": [],
    },
}


def resolve_workflow(settings: "Settings") -> dict[str, Any]:
    return WORKFLOWS.get(settings.workflow, WORKFLOWS["kotoba_deepseek"])


def apply_workflow(settings: "Settings", workflow_id: str) -> "Settings":
    """Return settings configured for one workflow, adjusted for the chosen sport mode."""
    if workflow_id not in WORKFLOWS:
        raise KeyError(f"Unknown workflow {workflow_id!r}")
    wf = WORKFLOWS[workflow_id]
    out = settings.copy()
    out.workflow = workflow_id
    for key, value in wf.get("settings", {}).items():
        setattr(out, key, value)
    out.steps = list(wf.get("steps", []))

    # Chinese modes must not keep Japanese-only weights or Japanese backends.
    mode_language = "ja"
    try:
        mode_language = str(load_mode(out.mode).get("language", "ja")).lower()
    except (OSError, ValueError):
        mode_language = "ja"
    if mode_language == "zh":
        if "kotoba" in (out.asr_model or "").lower() or out.asr_backend in ("haas", "reazonspeech"):
            out.asr_engine = "faster-whisper"
            out.asr_backend = "whisper"
            out.asr_model = "large-v3"
        out.max_chars_line = min(out.max_chars_line, 18)
        out.min_cue_chars = min(out.min_cue_chars, 4)
        out.max_cps = min(out.max_cps, 9.5)
    return out


def list_workflows() -> list[dict[str, Any]]:
    return [
        {k: v for k, v in wf.items() if k not in ("settings", "steps")}
        | {"id": key, "steps": list(wf.get("steps", [])), "settings": dict(wf.get("settings", {}))}
        for key, wf in WORKFLOWS.items()
    ]


# ---------------------------------------------------------------------------
# LLM providers
# ---------------------------------------------------------------------------

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "model_hint": "deepseek-flash — cheap, strong JP↔EN, JSON mode",
        "env": "DEEPSEEK_API_KEY",
        "docs": "https://platform.deepseek.com/api_keys",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1-mini",
        "model_hint": "gpt-4.1 / gpt-4.1-mini / gpt-4o — any vision-capable model for frames",
        "env": "OPENAI_API_KEY",
        "docs": "https://platform.openai.com/api-keys",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat",
        "model_hint": "one key, many models (Qwen3, Gemini, Claude, ...)",
        "env": "OPENROUTER_API_KEY",
        "docs": "https://openrouter.ai/keys",
    },
    "anthropic": {
        "label": "Claude (Anthropic)",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-5",
        "model_hint": "Anthropic's OpenAI-compatible endpoint; models: claude-sonnet-4-5, claude-opus-4-1",
        "env": "ANTHROPIC_API_KEY",
        "docs": "https://console.anthropic.com/settings/keys",
    },
    "lmstudio": {
        "label": "LM Studio (local)",
        "base_url": "http://localhost:1234/v1",
        "model": "local-model",
        "model_hint": "Load any model in LM Studio, start its server, no key needed",
        "env": "",
        "docs": "https://lmstudio.ai",
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "model_hint": "gemini-2.5-flash / -pro — long context, strong Japanese",
        "env": "GEMINI_API_KEY",
        "docs": "https://aistudio.google.com/apikey",
    },
    "ollama": {
        "label": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen3:8b",
        "model_hint": "qwen3:8b / qwen3:14b — offline, no key needed",
        "env": "OLLAMA_HOST",
        "docs": "https://ollama.com/download",
    },
    "custom": {
        "label": "Custom (OpenAI-compatible)",
        "base_url": "",
        "model": "",
        "model_hint": "any /v1/chat/completions endpoint (LM Studio, vLLM, ...)",
        "env": "OPENAI_API_KEY",
        "docs": "",
    },
}


def provider_config(settings: Settings) -> dict[str, str]:
    preset = PROVIDER_PRESETS.get(settings.llm_provider, PROVIDER_PRESETS["custom"])
    base_url = (settings.llm_base_url if settings.llm_provider == "custom" else preset["base_url"]) or preset["base_url"]
    model = settings.llm_model or preset["model"]
    return {
        "base_url": base_url.rstrip("/"),
        "model": model,
        "api_key": (
            ""
            if settings.llm_provider in ("ollama", "lmstudio")
            else get_secret("CUSTOM_API_KEY" if settings.llm_provider == "custom" else preset["env"])
        ),
    }


def is_local_endpoint(base_url: str) -> bool:
    """Local inference servers (Ollama, LM Studio, vLLM) need no API key."""
    low = (base_url or "").lower()
    return any(
        token in low
        for token in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "host.docker.internal")
    )


def key_required(settings: Settings) -> bool:
    cfg = provider_config(settings)
    return not cfg["api_key"] and not is_local_endpoint(cfg["base_url"])
