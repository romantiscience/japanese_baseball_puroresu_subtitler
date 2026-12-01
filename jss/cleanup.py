"""Optional first pass: make the source-language transcript readable.

Why it exists
-------------
Speech recognition gives you *words with timestamps*, not subtitles. Japanese and
Chinese broadcasts produce fragments, missing punctuation and mis-heard names.
Translating those fragments directly is what makes machine-translated subtitles
read badly: the translation step inherits every ASR mistake and every broken
line break.

This pass fixes the source text **in its own language** first:

* merge fragments into speakable sentences
* restore punctuation
* correct homophone/name errors when the glossary or the line makes it certain
* keep the meaning identical — it must never invent content

The full raw transcript is always kept, so you can:
  * translate from the cleaned text (better English subtitles), and
  * deliver a cleaned subtitle file in the original language for viewers who
    read Japanese/Chinese, or for bilingual subtitle tracks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from .config import Settings
from .glossary import Term
from .llm import LLMClient, LLMError, run_parallel
from .proc import LogBus, StepFailed
from .subtitles import Cue, flatten, has_cjk

LANGUAGE_NAMES = {"ja": "Japanese", "zh": "Chinese", "en": "English"}


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code or "the source language")


def build_system_prompt(mode: dict[str, Any], language: str, terms: Sequence[Term]) -> str:
    name = language_name(language)
    prompt = mode.get("prompt", {})
    bullets = [
        f"Rewrite each numbered {name} line into one clean, readable {name} subtitle line.",
        "Fix speech-recognition errors, add missing punctuation, and split run-on sentences.",
        "Keep the meaning exactly. Never add facts, names, scores or opinions that are not implied by the line.",
        "Keep sport terminology as spoken. Do not translate anything into English.",
        "Use the glossary for the spelling of names and technical terms when it applies.",
        "Do not add speaker labels, notes, brackets or stage directions.",
        "Do not merge two different speakers into one line.",
        "If a line is already clean, return it unchanged.",
    ]
    parts = [
        f"You are a professional {name} subtitle editor working on sports broadcasts.",
        mode.get("context", ""),
        "Rules:\n" + "\n".join(f"- {item}" for item in bullets),
    ]
    glossary = "\n".join(f"- {t.source} = {t.target}" for t in terms[:120])
    if glossary:
        parts.append(
            f"Reference vocabulary (use the source spellings; the target is only a hint):\n{glossary}"
        )
    parts.append(
        "Answer with JSON only: "
        '{"lines": {"<line number>": "<cleaned text>"}}'
    )
    return "\n\n".join(p for p in parts if p)


def _chunk_jobs(n: int, size: int) -> list[list[int]]:
    return [list(range(i, min(i + size, n))) for i in range(1, n + 1, size)]


class Cleaner:
    def __init__(
        self,
        settings: Settings,
        mode: dict[str, Any],
        terms: Sequence[Term],
        log: LogBus,
        language: str,
    ) -> None:
        from .config import key_required, provider_config

        cfg = provider_config(settings)
        if key_required(settings):
            raise StepFailed(
                "The cleanup pass needs a language model. Add an API key in .env, "
                "or pick a local Ollama/LM Studio provider, or turn the cleanup pass off."
            )
        self.settings = settings
        self.log = log
        self.language = language
        self.client = LLMClient(
            base_url=cfg["base_url"],
            model=cfg["model"],
            api_key=cfg["api_key"],
            on_retry=lambda message: log.warn(message),
        )
        self.system_prompt = build_system_prompt(mode, language, terms)
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def _one_chunk(self, jobs: list[int], cues: Sequence[Cue]) -> dict[int, str]:
        payload = "\n".join(f"{i} | {flatten(cues[i - 1].text)}" for i in jobs)
        try:
            data, result = self.client.json_chat(
                self.system_prompt,
                f"Clean these {self.language} subtitle lines:\n{payload}",
                temperature=0.2,
            )
        except (LLMError, ValueError) as exc:
            self.log.warn(f"Cleanup chunk starting at line {jobs[0]} failed: {exc}")
            return {}
        usage = result.usage or {}
        self.usage["calls"] += 1
        self.usage["prompt_tokens"] += int(usage.get("prompt_tokens", 0) or 0)
        self.usage["completion_tokens"] += int(usage.get("completion_tokens", 0) or 0)
        lines = data.get("lines", {}) if isinstance(data, dict) else {}
        out: dict[int, str] = {}
        for i in jobs:
            value = lines.get(str(i), lines.get(i))
            if isinstance(value, str) and value.strip():
                out[i] = value.strip()
        missing = [i for i in jobs if i not in out]
        if missing:
            self.log.warn(f"Cleanup returned no text for {len(missing)} line(s); originals kept.")
        return out

    def run(self, cues: Sequence[Cue], cancel=None, progress=None) -> tuple[list[Cue], dict]:
        n = len(cues)
        size = max(5, min(60, self.settings.llm_chunk_lines))
        jobs = _chunk_jobs(n, size)
        workers = max(1, min(4, self.settings.llm_workers))
        cleaned: dict[int, str] = {}

        for start in range(0, len(jobs), workers):
            if cancel is not None and cancel.is_set():
                break
            wave = jobs[start : start + workers]
            results = run_parallel(
                lambda _idx, job: self._one_chunk(job, cues),
                wave,
                workers=workers,
                on_error=lambda idx, exc: self.log.warn(f"Cleanup worker failed: {exc}"),
            )
            for result in results:
                cleaned.update(result or {})
            if progress:
                progress(min(n, start * size + len(wave) * size), n)

        out: list[Cue] = []
        changed = 0
        for i, cue in enumerate(cues, start=1):
            text = cleaned.get(i) or cue.text
            if text != cue.text:
                changed += 1
            out.append(
                Cue(
                    start=cue.start,
                    end=cue.end,
                    text=text,
                    source="cleanup",
                    meta={"raw": cue.text},
                )
            )
        stats = {
            "lines": n,
            "rewritten": changed,
            "language": self.language,
            "usage": self.usage,
        }
        self.log.ok(
            f"Cleaned {n} {self.language} lines ({changed} improved); raw transcript kept."
        )
        return out, stats


def clean_cues(
    cues: Sequence[Cue],
    settings: Settings,
    mode: dict[str, Any],
    terms: Sequence[Term],
    log: LogBus,
    language: str,
    cancel=None,
    progress=None,
) -> tuple[list[Cue], dict]:
    return Cleaner(settings, mode, terms, log, language).run(cues, cancel=cancel, progress=progress)


def write_archive(raw: Sequence[Cue], path: Path) -> Path:
    """Keep the untouched transcript for auditing and re-translation."""
    from .subtitles import write_srt

    path.parent.mkdir(parents=True, exist_ok=True)
    return write_srt(raw, path)
