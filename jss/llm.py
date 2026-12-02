"""Minimal OpenAI-compatible chat client built on `requests`.

Works with DeepSeek, OpenAI, OpenRouter, Gemini's OpenAI endpoint, Ollama
(`/v1`), LM Studio, vLLM — anything that speaks `/v1/chat/completions`.

No SDK: one dependency (`requests`), no version churn, and a JSON parser that
survives the usual model sloppiness (markdown fences, trailing commas,
preambles).
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import requests


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    raw: dict
    usage: dict
    elapsed: float


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        *,
        timeout: float = 180.0,
        max_retries: int = 4,
        on_retry: Callable[[str], None] | None = None,
    ) -> None:
        if not base_url:
            raise LLMError("No base URL configured for the LLM provider.")
        if not model:
            raise LLMError("No model configured for the LLM provider.")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.on_retry = on_retry or (lambda _msg: None)
        self._session = requests.Session()

    # -- low level ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        # OpenRouter likes these but they are optional.
        headers.setdefault("HTTP-Referer", "https://github.com/Japan-Sports-Subtitler")
        headers.setdefault("X-Title", "Chinese/Japanese Sports English Subtitler")
        return headers

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        json_mode: bool = False,
        timeout: float | None = None,
    ) -> LLMResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = f"{self.base_url}/chat/completions"
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            started = time.time()
            try:
                resp = self._session.post(
                    url,
                    headers=self._headers(),
                    data=json.dumps(payload),
                    timeout=timeout or self.timeout,
                )
            except requests.RequestException as exc:
                last_err = LLMError(f"Network error talking to {self.base_url}: {exc}")
                self._backoff(attempt, str(last_err))
                continue

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise LLMError(f"Provider returned non-JSON body: {resp.text[:300]}") from exc
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError(f"Provider returned no choices: {json.dumps(data)[:300]}")
                message = choices[0].get("message") or {}
                text = message.get("content") or ""
                if isinstance(text, list):  # some providers return content parts
                    text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
                return LLMResult(
                    text=text,
                    raw=data,
                    usage=data.get("usage", {}) or {},
                    elapsed=time.time() - started,
                )

            body = resp.text[:500]
            # 400s that mention json_object mean "retry without JSON mode".
            if resp.status_code == 400 and "response_format" in body and json_mode:
                payload.pop("response_format", None)
                json_mode = False
                self.on_retry("Provider rejected JSON mode — retrying without it.")
                continue

            if resp.status_code in (408, 409, 429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After")
                last_err = LLMError(f"HTTP {resp.status_code} from provider: {body}")
                self._backoff(attempt, str(last_err), retry_after=retry_after)
                continue

            if resp.status_code in (401, 403):
                raise LLMError(
                    f"Authentication failed (HTTP {resp.status_code}). Check the API key "
                    f"for this provider. Server said: {body}"
                )
            if resp.status_code == 404:
                raise LLMError(
                    f"Model or endpoint not found (HTTP 404) for '{self.model}' at "
                    f"{self.base_url}. Check the model name. Server said: {body}"
                )
            raise LLMError(f"HTTP {resp.status_code}: {body}")

        raise last_err or LLMError("LLM request failed for an unknown reason.")

    def _backoff(self, attempt: int, msg: str, retry_after: str | None = None) -> None:
        if attempt >= self.max_retries:
            raise LLMError(msg)
        delay = min(30.0, (2 ** (attempt - 1)) + random.uniform(0, 0.8))
        if retry_after:
            try:
                delay = min(60.0, float(retry_after))
            except ValueError:
                pass
        self.on_retry(f"{msg} — retrying in {delay:.1f}s (attempt {attempt}/{self.max_retries})")
        time.sleep(delay)

    # -- helpers -----------------------------------------------------------
    def json_chat(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> tuple[dict, LLMResult]:
        result = self.chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )
        return parse_json_loose(result.text), result


# ---------------------------------------------------------------------------
# Lenient JSON parsing
# ---------------------------------------------------------------------------


def parse_json_loose(text: str) -> dict:
    """Parse JSON that may be wrapped in prose or markdown fences."""
    if not text or not text.strip():
        raise LLMError("Model returned an empty response.")
    candidate = text.strip()

    fence = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1).strip()

    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass

    # Find the outermost {...}
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end > start:
        snippet = candidate[start : end + 1]
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            repaired = _repair_json(snippet)
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                pass
    raise LLMError(f"Could not parse JSON from model output: {text[:400]}")


def _repair_json(snippet: str) -> str:
    out = snippet
    out = re.sub(r",\s*([}\]])", r"\1", out)              # trailing commas
    out = re.sub(r"(?<!\\)\n", " ", out)                   # raw newlines inside
    out = re.sub(r"(?<![\w\\])'([^'\\]*)'(?=\s*:)", r'"\1"', out)  # single-quoted keys
    return out


# ---------------------------------------------------------------------------
# Concurrency helper
# ---------------------------------------------------------------------------


def run_parallel(
    fn: Callable[[int, Any], Any],
    items: list[Any],
    *,
    workers: int = 3,
    on_error: Callable[[int, Exception], None] | None = None,
) -> list[Any]:
    """Map `fn(index, item)` over items with a thread pool, preserving order.

    Worker count stays low on purpose: subtitle chunks are ordered narrative and
    rate limits punish bursts more than they punish parallelism.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    results: list[Any] = [None] * len(items)
    if not items:
        return results
    workers = max(1, min(workers, len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fn, i, item): i for i, item in enumerate(items)}
        for future in as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as exc:  # noqa: BLE001 - surfaced to the caller
                if on_error:
                    on_error(idx, exc)
                else:
                    raise
    return results