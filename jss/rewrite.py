"""Bilingual localisation: the layer that turns machine translation into
broadcast English, and that logs what it genuinely could not resolve.

Why this layer exists
---------------------
Japanese sports commentary drops subjects, encodes the score and the count in
fragments, and leans on vocabulary that means nothing outside its sport.
Line-by-line MT cannot fix that: it never sees that "打った" three lines later
names *who* hit it. This pass feeds the model both the Japanese (ground truth)
and the raw translation, plus the surrounding lines, so it can restore the
subject, fix the register, and keep move/role terminology consistent.

It also produces the investigation list: lines the model could not settle
without seeing the video. That list drives the optional vision pass.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .config import Settings, provider_config
from .glossary import Term
from .llm import LLMClient, LLMError, parse_json_loose, run_parallel
from .proc import LogBus, StepFailed
from .subtitles import Cue, has_cjk, katakana_ratio

MAX_PROMPT_GLOSSARY = 140


@dataclass
class Ambiguity:
    index: int                 # 1-based cue index
    jp: str
    en_current: str
    reason: str
    candidates: list[str] = field(default_factory=list)
    needs_vision: bool = True
    detected_by: str = "llm"
    timestamp_ms: int = 0
    resolved: bool = False
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "timestamp_ms": self.timestamp_ms,
            "jp": self.jp,
            "en_current": self.en_current,
            "reason": self.reason,
            "candidates": self.candidates,
            "needs_vision": self.needs_vision,
            "detected_by": self.detected_by,
            "resolved": self.resolved,
            "suggestion": self.suggestion,
        }


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------


def _bullets(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items if item)


def build_system_prompt(
    mode: dict[str, Any],
    terms: Sequence[Term],
    settings: Settings,
    language: str = "ja",
) -> str:
    prompt = mode.get("prompt", {})
    budget = settings.max_chars_line * settings.max_lines
    parts: list[str] = []
    parts.append(prompt.get("role", "You are a senior Japanese-to-English subtitler."))
    lang_name = {"ja": "Japanese", "zh": "Chinese"}.get(language, "Japanese")
    parts.append(
        f"You are localising {lang_name} sports commentary into English broadcast "
        f"subtitles, working from the {lang_name} transcript (the source of truth) "
        "and a raw machine translation (a draft you may ignore when it is wrong)."
    )
    if mode.get("context"):
        parts.append(f"Broadcast context:\n{mode['context']}")

    parts.append(
        "Hard requirements:\n"
        + _bullets(
            [
                "Return exactly one entry per input line, keyed by its line number. Never merge, split, drop or reorder lines.",
                f"Keep each line short enough for a two-line subtitle: aim for under {budget} characters. Do not add line breaks; wrapping is done later.",
                f"The {lang_name} decides the meaning. If the draft English contradicts it, throw the draft away and write the correct line.",
                "Use the glossary spellings verbatim whenever the Japanese term appears. The glossary beats your own preference.",
                "Never invent a name, score, count, inning or outcome that is not in the Japanese or the glossary.",
                "Write spoken broadcast English: present tense for live action, short clauses, no literary flourishes.",
                "No speaker labels, no stage directions, no notes, no quotation marks unless someone is quoted.",
            ]
        )
    )

    style = prompt.get("style", [])
    if style:
        parts.append("Style:\n" + _bullets(style))
    terminology = prompt.get("terminology", [])
    if terminology:
        parts.append("Terminology:\n" + _bullets(terminology))
    pitfalls = prompt.get("pitfalls", [])
    if pitfalls:
        parts.append("Known traps:\n" + _bullets(pitfalls))

    examples = prompt.get("examples", [])
    if examples:
        rendered = []
        for ex in examples:
            rendered.append(
                f"JP: {ex.get('jp','')}\nBAD: {ex.get('bad','')}\nGOOD: {ex.get('good','')}"
            )
        parts.append("Calibration examples:\n" + "\n\n".join(rendered))

    if terms:
        block = "\n".join(
            f"- {t.source} = {t.target}" for t in terms[:MAX_PROMPT_GLOSSARY]
        )
        parts.append(
            "Glossary for this job (authoritative; ignore entries that do not "
            f"appear):\n{block}"
        )

    parts.append(
        "Second job — flag what you cannot resolve from text alone. Add an "
        "ambiguity only when the line is genuinely undecidable without seeing "
        "the video (which move landed, who is on screen, whether a shot went "
        "in). Do not flag ordinary vocabulary you know cold."
    )
    parts.append(
        "Respond with JSON only:\n"
        '{"lines": {"<line number>": "<English subtitle text>"}, '
        '"ambiguities": [{"line": <number>, "jp": "<the Japanese>", '
        '"reason": "<why the frame decides it>", '
        '"candidates": ["<option A>", "<option B>"], '
        '"needs_vision": true}]}'
    )
    return "\n\n".join(parts)


def build_user_prompt(
    chunk: Sequence[Cue],
    raw: Sequence[Cue],
    global_index: int,
    context_lines: Sequence[tuple[str, str]],
) -> str:
    parts: list[str] = []
    if context_lines:
        ctx = "\n".join(f"{jp}  →  {en}" for jp, en in context_lines)
        parts.append(
            "Already-localised context (for continuity only — do NOT output these):\n"
            + ctx
        )
    lines = []
    for offset, (jp_cue, raw_cue) in enumerate(zip(chunk, raw)):
        number = global_index + offset
        jp_text = jp_cue.text.strip()
        draft = raw_cue.text.strip()
        if not draft:
            draft = "(no draft — translate directly from the Japanese)"
        elif draft == jp_text:
            draft = "(draft is untranslated Japanese)"
        lines.append(f"{number} | JP: {jp_text}\n     DRAFT: {draft}")
    parts.append("Lines to localise:\n" + "\n".join(lines))
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Heuristic safety net
# ---------------------------------------------------------------------------


def heuristic_flags(jp: str, en: str) -> list[str]:
    """Catch the failures a model will not self-report."""
    reasons: list[str] = []
    if not en.strip():
        reasons.append("Empty translation")
        return reasons
    if has_cjk(en):
        reasons.append("Untranslated Japanese characters in output")
    if katakana_ratio(jp) > 0.45 and len(en.split()) <= 2 and len(jp) > 6:
        reasons.append("Dense katakana reduced to a very short phrase")
    jp_len = len(jp.replace(" ", ""))
    en_words = len(en.split())
    if jp_len > 12 and en_words <= 2:
        reasons.append("Suspiciously short translation (content likely dropped)")
    if en.isupper() and len(en) > 40:
        reasons.append("All-caps output")
    if en.count("(") != en.count(")"):
        reasons.append("Unbalanced parentheses")
    return reasons


# ---------------------------------------------------------------------------
# Main pass
# ---------------------------------------------------------------------------


class Rewriter:
    def __init__(
        self,
        settings: Settings,
        mode: dict[str, Any],
        terms: Sequence[Term],
        log: LogBus,
        language: str = "ja",
    ) -> None:
        from .config import key_required

        cfg = provider_config(settings)
        if key_required(settings):
            raise StepFailed(
                f"No API key found for provider '{settings.llm_provider}'. "
                "Add it to .env (see .env.example), or point the provider at a local "
                "Ollama/LM Studio endpoint."
            )
        self.settings = settings
        self.mode = mode
        self.terms = list(terms)
        self.log = log
        self.client = LLMClient(
            base_url=cfg["base_url"],
            model=cfg["model"],
            api_key=cfg["api_key"],
            on_retry=lambda msg: log.warn(msg),
        )
        self.system_prompt = build_system_prompt(mode, self.terms, settings, language)
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    # -- one chunk ---------------------------------------------------------
    def _process_chunk(
        self,
        jobs: list[int],
        jp: list[Cue],
        raw: list[Cue],
        context_lines: list[tuple[str, str]],
    ) -> tuple[dict[int, str], list[Ambiguity]]:
        user_prompt = build_user_prompt(
            [jp[i - 1] for i in jobs],
            [raw[i - 1] for i in jobs],
            jobs[0],
            context_lines,
        )
        try:
            data, result = self.client.json_chat(
                self.system_prompt, user_prompt, temperature=self.settings.llm_temperature
            )
        except (LLMError, ValueError) as exc:
            self.log.warn(f"Chunk at line {jobs[0]} failed ({exc}); keeping drafts.")
            return ({i: raw[i - 1].text for i in jobs}, [])

        usage = result.usage or {}
        self.usage["prompt_tokens"] += int(usage.get("prompt_tokens", 0) or 0)
        self.usage["completion_tokens"] += int(usage.get("completion_tokens", 0) or 0)
        self.usage["calls"] += 1

        lines = data.get("lines", {}) if isinstance(data, dict) else {}
        if not isinstance(lines, dict):
            lines = {}
        out: dict[int, str] = {}
        missing = 0
        for i in jobs:
            value = lines.get(str(i))
            if value is None:
                value = lines.get(i)  # some models emit int keys
            if value is None:
                missing += 1
                out[i] = raw[i - 1].text
            else:
                out[i] = str(value).strip()
        if missing:
            self.log.warn(f"Model skipped {missing} line(s) near {jobs[0]}; drafts kept.")

        ambiguities: list[Ambiguity] = []
        for item in data.get("ambiguities", []) or []:
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("line") or item.get("index") or 0)
            except (TypeError, ValueError):
                continue
            if number < 1 or number > len(jp):
                continue
            cue = jp[number - 1]
            ambiguities.append(
                Ambiguity(
                    index=number,
                    jp=item.get("jp") or cue.text,
                    en_current=out.get(number, raw[number - 1].text),
                    reason=str(item.get("reason", ""))[:400],
                    candidates=[str(c) for c in (item.get("candidates") or [])][:4],
                    needs_vision=bool(item.get("needs_vision", True)),
                    detected_by="llm",
                    timestamp_ms=cue.start,
                )
            )
        return out, ambiguities

    # -- whole transcript --------------------------------------------------
    def run(
        self,
        jp_cues: Sequence[Cue],
        raw_cues: Sequence[Cue],
        cancel=None,
        progress=None,
    ) -> tuple[list[Cue], list[Ambiguity], dict]:
        n = len(jp_cues)
        chunk_size = max(5, min(60, self.settings.llm_chunk_lines))
        ctx_len = max(0, min(chunk_size - 1, self.settings.llm_context_lines))
        workers = max(1, min(6, self.settings.llm_workers))

        jobs = [list(range(i, min(i + chunk_size, n + 1))) for i in range(1, n + 1, chunk_size)]
        polished: dict[int, str] = {}
        ambiguities: list[Ambiguity] = []
        done = 0

        self.log.info(
            f"Localising {n} lines in {len(jobs)} chunks "
            f"(model {self.client.model}, {workers} parallel, {ctx_len} lines of context)"
        )

        for wave_start in range(0, len(jobs), workers):
            if cancel is not None and cancel.is_set():
                break
            wave = jobs[wave_start : wave_start + workers]

            def make_context(first_line: int) -> list[tuple[str, str]]:
                start = max(0, first_line - 1 - ctx_len)
                pairs = []
                for i in range(start, first_line - 1):
                    if (i + 1) in polished:
                        pairs.append((jp_cues[i].text, polished[i + 1]))
                return pairs[-ctx_len:]

            wave_results = run_parallel(
                lambda _idx, job: self._process_chunk(
                    job, jp_cues, raw_cues, make_context(job[0])
                ),
                wave,
                workers=workers,
                on_error=lambda idx, exc: self.log.warn(f"Chunk {idx} crashed: {exc}"),
            )

            for job, result in zip(wave, wave_results):
                if not result:
                    for i in job:
                        polished[i] = raw_cues[i - 1].text
                    continue
                mapping, flags = result
                polished.update(mapping)
                ambiguities.extend(flags)
                done += len(job)
                if progress:
                    progress(done, n)
                if done % 200 < chunk_size:
                    self.log.info(f"  … {done}/{n} lines localised")

        # Fill anything the cancel left behind.
        for i in range(1, n + 1):
            polished.setdefault(i, raw_cues[i - 1].text)

        out: list[Cue] = []
        flags_by_index: dict[int, list[Ambiguity]] = {}
        for amb in ambiguities:
            flags_by_index.setdefault(amb.index, []).append(amb)

        for i, jp_cue in enumerate(jp_cues, start=1):
            text = polished[i].strip()
            cue = Cue(
                start=jp_cue.start,
                end=jp_cue.end,
                text=text,
                index=i,
                source="llm",
                meta={"jp": jp_cue.text},
            )
            reasons = heuristic_flags(jp_cue.text, text)
            if reasons:
                cue.meta["flags"] = reasons
                amb = Ambiguity(
                    index=i,
                    jp=jp_cue.text,
                    en_current=text,
                    reason="; ".join(reasons),
                    detected_by="heuristic",
                    timestamp_ms=jp_cue.start,
                )
                ambiguities.append(amb)
                flags_by_index.setdefault(i, []).append(amb)
            if i in flags_by_index:
                cue.meta["ambiguous"] = True
            out.append(cue)

        stats = {
            "lines": n,
            "chunks": len(jobs),
            "ambiguities": len(ambiguities),
            "usage": self.usage,
            "model": self.client.model,
        }
        self.log.ok(
            f"Localised {n} lines; {len(ambiguities)} line(s) flagged for review "
            f"({self.usage['calls']} API calls)"
        )
        return out, ambiguities, stats


def rewrite_cues(
    jp_cues: Sequence[Cue],
    raw_cues: Sequence[Cue],
    settings: Settings,
    mode: dict[str, Any],
    terms: Sequence[Term],
    log: LogBus,
    cancel=None,
    progress=None,
    language: str = "ja",
) -> tuple[list[Cue], list[Ambiguity], dict]:
    rewriter = Rewriter(settings, mode, terms, log, language)
    return rewriter.run(jp_cues, raw_cues, cancel=cancel, progress=progress)


# ---------------------------------------------------------------------------
# Glossary learning: surface recurring terms the glossary does not cover
# ---------------------------------------------------------------------------

_KATA_RE = __import__("re").compile(r"[\u30a1-\u30fa]{3,}")
_KANJI_RE = __import__("re").compile(r"[\u4e00-\u9fff]{2,6}")


def candidate_terms(
    jp_cues: Sequence[Cue],
    en_cues: Sequence[Cue],
    terms: Sequence[Term],
    *,
    min_count: int = 2,
    limit: int = 60,
) -> list[dict]:
    """Find recurring Japanese terms that are missing from the glossary.

    Cheap, deterministic, and reviewable: we surface counts and the English
    lines they produced, so a human can approve a one-word addition instead of
    reading the whole show again.
    """
    known = {t.key() for t in terms}
    counts: dict[str, list[int]] = {}
    for cue in jp_cues:
        for match in list(_KATA_RE.findall(cue.text)) + list(_KANJI_RE.findall(cue.text)):
            counts.setdefault(match, []).append(cue.index)

    out = []
    for term, indices in counts.items():
        if len(indices) < min_count:
            continue
        if hashlib.md5(term.encode("utf-8")).hexdigest()[:3] in ("000",):
            continue
        from .glossary import normalize_term

        if normalize_term(term) in known:
            continue
        sample = []
        for idx in indices[:3]:
            if 0 < idx <= len(en_cues):
                sample.append(en_cues[idx - 1].text)
        out.append(
            {
                "jp": term,
                "count": len(indices),
                "first_line": indices[0],
                "en_samples": sample,
            }
        )
    out.sort(key=lambda x: (-x["count"], x["jp"]))
    return out[:limit]


def save_ambiguities(path: Path, ambiguities: Sequence[Ambiguity]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [a.to_dict() for a in ambiguities]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_ambiguities(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []