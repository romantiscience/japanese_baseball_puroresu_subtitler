"""Machine translation pass (DeepL or LLM), producing a raw English track.

Design notes
------------
* DeepL is used *with a glossary* and with the previous cue passed as `context`,
  which measurably fixes the "dropped subject" problem that line-by-line MT
  creates on Japanese.
* Every MT call is cached per (engine, glossary fingerprint, text) in
  `work/<project>/cache/mt.json`, so re-running a 3-hour show after a crash
  costs nothing for the lines already done.
* If no MT provider is configured the step is skipped; the bilingual LLM step
  then translates from Japanese directly. That is a supported mode, not an
  error.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

import requests

from .config import Settings, get_secret
from .glossary import Term, protect
from .llm import LLMClient, run_parallel
from .proc import LogBus, StepFailed
from .subtitles import Cue, has_cjk

DEEPL_FREE = "https://api-free.deepl.com"
DEEPL_PAID = "https://api.deepl.com"


class Cache:
    """Tiny JSON cache. Writes are atomic-ish and batched."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.data: dict[str, str] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.data = {}
        self._dirty = 0

    @staticmethod
    def key(*parts: str) -> str:
        h = hashlib.sha256()
        for part in parts:
            h.update(part.encode("utf-8", "replace"))
            h.update(b"\x1f")
        return h.hexdigest()[:32]

    def get(self, key: str) -> str | None:
        with self._lock:
            return self.data.get(key)

    def put(self, key: str, value: str) -> None:
        with self._lock:
            self.data[key] = value
            self._dirty += 1
            if self._dirty >= 40:
                self._flush_locked()

    def _flush_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        self._dirty = 0

    def flush(self) -> None:
        with self._lock:
            self._flush_locked()


# ---------------------------------------------------------------------------
# DeepL (raw HTTP: no SDK, no version drift)
# ---------------------------------------------------------------------------


class DeepLClient:
    def __init__(self, api_key: str, log: LogBus, *, timeout: float = 90.0) -> None:
        if not api_key:
            raise StepFailed(
                "No DeepL API key found. Put DEEPL_API_KEY=... in .env (copy "
                ".env.example), or set the translation provider to 'llm'/'none' "
                "in the GUI to translate with the LLM only."
            )
        self.api_key = api_key
        self.log = log
        self.timeout = timeout
        # Free keys end in ':fx' and require the api-free host. Free tier max ~2MB/10min.
        self.base = DEEPL_FREE if api_key.strip().endswith(":fx") else DEEPL_PAID
        self.session = requests.Session()
        self.glossary_id: str | None = None

    def _post(self, path: str, *, json_body=None, data=None, files=None):
        headers = {"Authorization": f"DeepL-Auth-Key {self.api_key}"}
        url = f"{self.base}{path}"
        for attempt in range(1, 5):
            try:
                resp = self.session.post(
                    url,
                    headers=headers,
                    json=json_body,
                    data=data,
                    files=files,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                if attempt == 4:
                    raise StepFailed(f"DeepL network error: {exc}") from exc
                time.sleep(2 * attempt)
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 456:  # quota exceeded
                raise StepFailed(
                    "DeepL quota exceeded (HTTP 456). Top up, or switch the "
                    "translation provider to 'llm' and let the LLM translate."
                )
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(2 * attempt)
                continue
            if resp.status_code in (401, 403):
                raise StepFailed(
                    f"DeepL rejected the API key (HTTP {resp.status_code}). "
                    f"Check DEEPL_API_KEY and that it matches the host "
                    f"({'api-free' if self.base == DEEPL_FREE else 'api'}.deepl.com)."
                )
            raise StepFailed(f"DeepL error HTTP {resp.status_code}: {resp.text[:300]}")
        raise StepFailed("DeepL request failed.")

    def ensure_glossary(self, terms: Sequence[Term], target_lang: str = "EN-US") -> str | None:
        """Create (or reuse) a DeepL glossary built from our CSV."""
        usable = [t for t in terms if t.source.strip() and t.target.strip()][:1000]
        if len(usable) < 2:
            return None
        payload = "\n".join(f"{t.source}\t{t.target}" for t in usable)
        fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        name = f"jss-{fingerprint}"

        # Reuse an existing glossary with the same name, if any.
        try:
            existing = self._get_glossaries()
            for g in existing:
                if g.get("name") == name:
                    self.glossary_id = g.get("glossary_id")
                    self.log.ok(f"DeepL glossary reused ({len(usable)} terms)")
                    return self.glossary_id
        except StepFailed:
            existing = []

        body = {
            "name": name,
            "source_lang": "ja",
            "target_lang": target_lang,
            "entries": payload,
            "entries_format": "tsv",
        }
        try:
            data = self._post("/v2/glossaries", json_body=body)
            self.glossary_id = data.get("glossary_id")
            self.log.ok(f"DeepL glossary created ({len(usable)} terms)")
            return self.glossary_id
        except StepFailed as exc:
            self.log.warn(
                f"Could not create a DeepL glossary ({exc}). Continuing without "
                "one — the LLM pass still enforces your terms."
            )
            return None

    def _get_glossaries(self) -> list[dict]:
        headers = {"Authorization": f"DeepL-Auth-Key {self.api_key}"}
        resp = self.session.get(
            f"{self.base}/v2/glossaries", headers=headers, timeout=self.timeout
        )
        if resp.status_code != 200:
            return []
        return resp.json().get("glossaries", [])

    def translate(
        self,
        texts: Sequence[str],
        *,
        context: str = "",
        target_lang: str = "EN-US",
    ) -> list[str]:
        if not texts:
            return []
        body: dict = {
            "text": list(texts),
            "source_lang": "JA",
            "target_lang": target_lang,
            "preserve_formatting": True,
            "split_sentences": "nonewlines",
        }
        if self.glossary_id:
            body["glossary_id"] = self.glossary_id
        if context:
            body["context"] = context[:2000]
        data = self._post("/v2/translate", json_body=body)
        return [item.get("text", "") for item in data.get("translations", [])]


# ---------------------------------------------------------------------------
# Input guards
# ---------------------------------------------------------------------------

_NON_TRANSLATABLE = ("♪", "（拍手）", "(拍手)", "（歓声）", "(歓声)", "（無音）")


def is_translatable(text: str) -> bool:
    if not text.strip():
        return False
    if all(ch in "♪ ・…—-ー。、!?！？" for ch in text):
        return False
    return True


# ---------------------------------------------------------------------------
# Main pass
# ---------------------------------------------------------------------------


def translate_cues(
    cues: Sequence[Cue],
    settings: Settings,
    terms: Sequence[Term],
    log: LogBus,
    work_dir: Path,
    cancel=None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[Cue], dict]:
    """Produce a raw English track aligned 1:1 with `cues`.

    Cues that are pure noise keep empty text and are transparently passed
    through to the rewrite step, which will drop or keep them deliberately.
    """
    provider = (settings.mt_provider or "none").lower()
    stats = {"provider": provider, "translated": 0, "cached": 0, "skipped": 0, "failed": 0}

    if provider in ("none", "off", ""):
        log.info("MT step skipped — the LLM pass will translate straight from Japanese.")
        stats["skipped"] = len(cues)
        return [Cue(c.start, c.end, "", source="mt") for c in cues], stats

    cache = Cache(work_dir / "cache" / "mt.json")
    glossary_fp = hashlib.sha256(
        "|".join(f"{t.source}={t.target}" for t in terms).encode("utf-8")
    ).hexdigest()[:12]

    if provider == "deepl":
        client = DeepLClient(get_secret("deepl"), log)
        client.ensure_glossary(terms)
        engine = "deepl"

        def translate_batch(batch: Sequence[Cue], ctx: str) -> list[str]:
            texts = [c.text for c in batch]
            return client.translate(texts, context=ctx)

    elif provider == "llm":
        engine = "llm"
        client = _build_llm_client(settings, log)
        from .translate import _llm_glossary_block  # local alias

        glossary_block = _llm_glossary_block(terms)

        def translate_batch(batch: Sequence[Cue], ctx: str) -> list[str]:
            return _llm_translate(client, batch, glossary_block, ctx, log)

    else:
        raise StepFailed(f"Unknown translation provider: {provider!r}")

    engine = Cache.key("draft-v2", engine, settings.llm_provider, settings.llm_base_url, settings.llm_model)
    out: list[Cue | None] = [None] * len(cues)
    todo: list[int] = []
    pending_texts: list[str] = []

    for i, cue in enumerate(cues):
        text = cue.text.strip()
        if not is_translatable(text):
            out[i] = Cue(cue.start, cue.end, "", source="mt")
            stats["skipped"] += 1
            continue
        key = Cache.key(engine, glossary_fp, text)
        hit = cache.get(key)
        if hit is not None:
            out[i] = Cue(cue.start, cue.end, hit, source="mt")
            stats["cached"] += 1
            continue
        todo.append(i)
        pending_texts.append(text)

    if todo:
        log.info(
            f"Translating {len(todo)} lines with {provider}"
            + (f" ({stats['cached']} from cache)" if stats["cached"] else "")
        )
    else:
        log.ok("Translation fully served from cache.")

    BATCH = 40
    batches = [todo[i : i + BATCH] for i in range(0, len(todo), BATCH)]
    total_done = 0

    def work(_idx: int, batch: list[int]) -> tuple[list[int], list[str] | None]:
        if cancel is not None and cancel.is_set():
            return batch, None
        # Give the engine the previous cues as context (subject continuity).
        first = batch[0]
        ctx_cues = cues[max(0, first - 3) : first]
        ctx = " ".join(c.text for c in ctx_cues if c.text).strip()
        try:
            results = translate_batch([cues[i] for i in batch], ctx)
        except Exception as exc:  # noqa: BLE001 - batch failure is recoverable
            log.warn(f"Translation batch failed ({exc}); retrying line by line.")
            results = []
            for i in batch:
                try:
                    results.append(translate_batch([cues[i]], ctx)[0])
                except Exception as exc2:  # noqa: BLE001
                    log.warn(f"  line {cues[i].index}: {exc2}")
                    results.append("")
        return batch, results

    results = run_parallel(work, batches, workers=2 if provider == "deepl" else 3)

    for result in results:
        if not result:
            continue
        batch, translated = result
        if translated is None:
            continue
        for idx, text in zip(batch, translated):
            if not isinstance(text, str) or not text.strip():
                continue
            text = protect(text.strip(), terms)
            cue = cues[idx]
            out[idx] = Cue(cue.start, cue.end, text, source="mt")
            cache.put(Cache.key(engine, glossary_fp, cue.text.strip()), text)
            stats["translated"] += 1
        total_done += len(batch)
        if progress:
            progress(total_done, len(todo))

    # Any hole left (cancelled / failed) becomes the original Japanese so the
    # rewrite step still sees a source it can work from.
    for i, cue in enumerate(cues):
        if out[i] is None:
            out[i] = Cue(cue.start, cue.end, "", index=i + 1, source="mt")
            stats["failed"] += 1

    cache.flush()
    final = [c for c in out if c is not None]
    log.ok(
        f"Raw English track: {len(final)} cues "
        f"({stats['translated']} translated, {stats['cached']} cached, "
        f"{stats['skipped']} non-speech)"
    )
    return final, stats


def _build_llm_client(settings: Settings, log: LogBus) -> LLMClient:
    from .config import key_required, provider_config

    cfg = provider_config(settings)
    if key_required(settings):
        raise StepFailed(
            f"No API key for provider '{settings.llm_provider}'. "
            f"Set it in .env (see .env.example), or pick a local Ollama provider."
        )
    return LLMClient(
        base_url=cfg["base_url"],
        model=cfg["model"],
        api_key=cfg["api_key"],
        on_retry=lambda msg: log.warn(msg),
    )


def _llm_glossary_block(terms: Sequence[Term], limit: int = 120) -> str:
    lines = [f"- {t.source} = {t.target}" for t in terms[:limit]]
    return "\n".join(lines)


_MT_SYSTEM = """You are a Japanese-to-English subtitler for sports broadcasts.
Translate each numbered Japanese line into one English subtitle line.

Rules:
- One output line per input line, same numbering, no merging, no splitting.
- Use the glossary terms exactly as given when the Japanese matches them.
- Restore dropped subjects only when certain from context; otherwise keep it neutral.
- Broadcast register: short, spoken English. No ellipsis padding, no notes.
- Keep proper nouns in the glossary spelling. Never invent names.
Output strict JSON: {"lines": {"1": "...", "2": "..."}}"""


def _llm_translate(
    client: LLMClient,
    batch: Sequence[Cue],
    glossary_block: str,
    ctx: str,
    log: LogBus,
) -> list[str]:
    numbered = "\n".join(f"{i + 1}. {c.text}" for i, c in enumerate(batch))
    user = ""
    if ctx:
        user += f"Previous context (do not translate): {ctx}\n\n"
    if glossary_block:
        user += f"Glossary (authoritative):\n{glossary_block}\n\n"
    user += f"Translate these lines:\n{numbered}"
    data, _ = client.json_chat(_MT_SYSTEM, user, temperature=0.15)
    lines = data.get("lines", {}) if isinstance(data, dict) else {}
    out: list[str] = []
    for i, cue in enumerate(batch):
        value = lines.get(str(i + 1)) or lines.get(i + 1) or ""
        out.append(value.strip() if isinstance(value, str) else "")
    return out