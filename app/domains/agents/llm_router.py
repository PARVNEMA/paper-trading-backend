"""Multi-provider LLM router with failover, prompt-hash caching, and budget guards.

Failover priority: Gemini AI Studio -> Groq -> optional Ollama.
Framework-agnostic: contains no ``fastapi`` imports.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

import httpx
from langsmith import traceable
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.langsmith import ensure_langsmith_pydantic_rebuild
from app.domains.agents.models import LLMResponseCache

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SchemaT = TypeVar("SchemaT", bound=BaseModel)

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def compute_prompt_hash(*, prompt_version: str, schema_name: str, system_prompt: str, user_prompt: str) -> str:
    """Compute a deterministic SHA-256 hash for ``llm_response_cache`` lookup."""
    payload = json.dumps(
        {
            "prompt_version": prompt_version,
            "schema_name": schema_name,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Strip optional markdown code fences and parse a JSON object."""
    cleaned = _CODE_FENCE_RE.sub("", raw_text).strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("LLM response JSON root must be an object")
    return data


@dataclass(slots=True)
class RawLLMResult:
    """Raw completion returned by a provider adapter."""

    text: str
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(slots=True)
class LLMCallResult:
    """Structured invocation result including telemetry and cache metadata."""

    parsed: dict[str, Any] | None
    provider: str
    model: str
    prompt_version: str
    prompt_hash: str
    cache_hit: bool
    tokens_in: int
    tokens_out: int
    latency_ms: int
    status: str  # "OK" | "CACHE_HIT" | "PAUSED" | "BUDGET_EXCEEDED" | "SCHEMA_ERROR" | "FAILED"
    error_message: str | None = None


@dataclass(slots=True)
class RunBudget:
    """Mutable per-run LLM usage tracker enforcing hard call and token caps."""

    max_calls: int
    max_tokens: int
    calls_used: int = 0
    cache_hits: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    warnings: list[str] = field(default_factory=list)
    db_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def total_tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def can_make_live_call(self) -> bool:
        return self.calls_used < self.max_calls and self.total_tokens < self.max_tokens


class LLMProviderClient(Protocol):
    """Protocol implemented by Gemini, Groq, Ollama, and test fake providers."""

    name: str
    model: str

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult: ...


class GeminiProvider:
    """Google Gemini AI Studio adapter using the ``google-genai`` SDK."""

    def __init__(self, api_key: str, model: str) -> None:
        self.name = "gemini"
        self.model = model
        self._api_key = api_key

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult:
        def _call() -> RawLLMResult:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=self._api_key)
            config = types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=0.2,
            )
            resp = client.models.generate_content(
                model=self.model,
                contents=user_prompt,
                config=config,
            )
            text = resp.text or ""
            usage = getattr(resp, "usage_metadata", None)
            tok_in = int(getattr(usage, "prompt_token_count", 0) or 0)
            tok_out = int(getattr(usage, "candidates_token_count", 0) or 0)
            return RawLLMResult(text=text, tokens_in=tok_in, tokens_out=tok_out)

        return await asyncio.wait_for(asyncio.to_thread(_call), timeout=timeout_seconds)


class GroqProvider:
    """Groq free-tier adapter using the official ``groq`` SDK."""

    def __init__(self, api_key: str, model: str) -> None:
        self.name = "groq"
        self.model = model
        self._api_key = api_key

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult:
        def _call() -> RawLLMResult:
            from groq import Groq

            client = Groq(api_key=self._api_key, timeout=timeout_seconds)
            resp = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            content = resp.choices[0].message.content or ""
            usage = getattr(resp, "usage", None)
            tok_in = int(getattr(usage, "prompt_tokens", 0) or 0)
            tok_out = int(getattr(usage, "completion_tokens", 0) or 0)
            return RawLLMResult(text=content, tokens_in=tok_in, tokens_out=tok_out)

        return await asyncio.wait_for(asyncio.to_thread(_call), timeout=timeout_seconds)


class OllamaProvider:
    """Optional local Ollama adapter over HTTP ``/api/chat``."""

    def __init__(self, base_url: str, model: str) -> None:
        self.name = "ollama"
        self.model = model
        self._base_url = base_url.rstrip("/")

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult:
        url = f"{self._base_url}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        text = str(data.get("message", {}).get("content", ""))
        tok_in = int(data.get("prompt_eval_count", 0) or 0)
        tok_out = int(data.get("eval_count", 0) or 0)
        return RawLLMResult(text=text, tokens_in=tok_in, tokens_out=tok_out)


def build_default_providers(settings: Settings | None = None) -> list[LLMProviderClient]:
    """Build configured providers in strict priority order: Gemini -> Groq -> Ollama."""
    cfg = settings or get_settings()
    providers: list[LLMProviderClient] = []
    if cfg.GEMINI_API_KEY:
        providers.append(GeminiProvider(api_key=cfg.GEMINI_API_KEY, model=cfg.GEMINI_MODEL))
    if cfg.GROQ_API_KEY:
        providers.append(GroqProvider(api_key=cfg.GROQ_API_KEY, model=cfg.GROQ_MODEL))
    if cfg.OLLAMA_BASE_URL:
        providers.append(OllamaProvider(base_url=cfg.OLLAMA_BASE_URL, model=cfg.OLLAMA_MODEL))
    return providers


ensure_langsmith_pydantic_rebuild()


@traceable(run_type="llm", name="llm_router.generate_json")
async def _generate_json_traced(
    provider: LLMProviderClient,
    *,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: float,
    prompt_version: str,
    schema_name: str,
    attempt: int,
    langsmith_extra: dict[str, Any] | None = None,
) -> RawLLMResult:
    """Execute one provider call as a traced LangSmith LLM span."""
    del prompt_version, schema_name, attempt, langsmith_extra
    return await provider.generate_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        timeout_seconds=timeout_seconds,
    )


class LLMRouter:
    """Routes structured-output calls with caching, failover, repair retry, and budgets."""

    def __init__(
        self,
        providers: Sequence[LLMProviderClient] | None = None,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._providers: list[LLMProviderClient] = (
            list(providers) if providers is not None else build_default_providers(self._settings)
        )

    @property
    def providers(self) -> list[LLMProviderClient]:
        return self._providers

    async def invoke_structured(
        self,
        *,
        schema: type[SchemaT],
        prompt_version: str,
        system_prompt: str,
        user_prompt: str,
        budget: RunBudget,
        db: AsyncSession | None = None,
        use_cache: bool = True,
        ai_paused: bool | None = None,
    ) -> LLMCallResult:
        """Invoke providers with cache lookup, at most 1 repair retry, and failover."""
        schema_name = schema.__name__
        prompt_hash = compute_prompt_hash(
            prompt_version=prompt_version,
            schema_name=schema_name,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

        paused = self._settings.AI_PAUSED if ai_paused is None else ai_paused
        if paused:
            return LLMCallResult(
                parsed=None,
                provider="none",
                model="none",
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                cache_hit=False,
                tokens_in=0,
                tokens_out=0,
                latency_ms=0,
                status="PAUSED",
                error_message="AI_PAUSED kill switch is active",
            )

        # 1. Check deterministic prompt cache first (0 tokens)
        if use_cache and self._settings.LLM_CACHE_ENABLED and db is not None:
            async with budget.db_lock:
                cached = await db.execute(select(LLMResponseCache).where(LLMResponseCache.prompt_hash == prompt_hash))
                row = cached.scalars().first()
            if row is not None:
                budget.cache_hits += 1
                return LLMCallResult(
                    parsed=row.response_json,
                    provider=row.provider,
                    model=row.model,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    cache_hit=True,
                    tokens_in=0,
                    tokens_out=0,
                    latency_ms=0,
                    status="CACHE_HIT",
                )

        # 2. Enforce run budget before any live call
        if not budget.can_make_live_call():
            msg = (
                f"LLM budget exceeded (calls={budget.calls_used}/{budget.max_calls}, "
                f"tokens={budget.total_tokens}/{budget.max_tokens})"
            )
            budget.warnings.append(msg)
            return LLMCallResult(
                parsed=None,
                provider="none",
                model="none",
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                cache_hit=False,
                tokens_in=0,
                tokens_out=0,
                latency_ms=0,
                status="BUDGET_EXCEEDED",
                error_message=msg,
            )

        if not self._providers:
            return LLMCallResult(
                parsed=None,
                provider="none",
                model="none",
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                cache_hit=False,
                tokens_in=0,
                tokens_out=0,
                latency_ms=0,
                status="FAILED",
                error_message="No LLM provider configured",
            )

        schema_hint = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        full_system = f"{system_prompt}\n" f"Respond ONLY with a valid JSON object matching this schema:\n{schema_hint}"

        last_error = "All providers failed"
        last_status = "FAILED"
        last_provider = "none"
        last_model = "none"
        total_tok_in = 0
        total_tok_out = 0
        total_latency_ms = 0

        # 3. Try providers in order: Gemini -> Groq -> Ollama
        for provider in self._providers:
            last_provider = provider.name
            last_model = provider.model
            attempt_prompt = user_prompt

            # Allow at most 1 repair retry on JSON / Pydantic validation errors
            for attempt in range(2):
                if not budget.can_make_live_call():
                    budget.warnings.append("LLM budget reached during retry/failover")
                    return LLMCallResult(
                        parsed=None,
                        provider=provider.name,
                        model=provider.model,
                        prompt_version=prompt_version,
                        prompt_hash=prompt_hash,
                        cache_hit=False,
                        tokens_in=total_tok_in,
                        tokens_out=total_tok_out,
                        latency_ms=total_latency_ms,
                        status="BUDGET_EXCEEDED",
                        error_message="LLM budget reached during retry/failover",
                    )

                t0 = time.perf_counter()
                budget.calls_used += 1
                try:
                    raw = await _generate_json_traced(
                        provider,
                        system_prompt=full_system,
                        user_prompt=attempt_prompt,
                        timeout_seconds=self._settings.LLM_TIMEOUT_SECONDS,
                        prompt_version=prompt_version,
                        schema_name=schema_name,
                        attempt=attempt,
                        langsmith_extra={
                            "metadata": {
                                "ls_provider": provider.name,
                                "ls_model_name": provider.model,
                                "prompt_version": prompt_version,
                                "schema_name": schema_name,
                                "attempt": attempt,
                            }
                        },
                    )
                except Exception as exc:
                    elapsed = int((time.perf_counter() - t0) * 1000)
                    total_latency_ms += elapsed
                    last_error = f"{provider.name} error: {exc}"
                    last_status = "FAILED"
                    logger.warning(
                        "LLM provider %s (%s) failed, failing over: %s",
                        provider.name,
                        provider.model,
                        exc,
                    )
                    budget.warnings.append(f"Failover from {provider.name}: {type(exc).__name__}")
                    break  # Move to next provider

                elapsed = int((time.perf_counter() - t0) * 1000)
                total_latency_ms += elapsed
                total_tok_in += raw.tokens_in
                total_tok_out += raw.tokens_out
                budget.tokens_in += raw.tokens_in
                budget.tokens_out += raw.tokens_out

                try:
                    raw_obj = extract_json_object(raw.text)
                    validated = schema.model_validate(raw_obj)
                    validated_dict = validated.model_dump(mode="json")
                except (json.JSONDecodeError, ValueError, ValidationError) as parse_exc:
                    last_error = f"{provider.name} schema validation error: {parse_exc}"
                    last_status = "SCHEMA_ERROR"
                    logger.warning(
                        "LLM provider %s attempt %d failed validation: %s",
                        provider.name,
                        attempt + 1,
                        parse_exc,
                    )
                    if attempt == 0:
                        attempt_prompt = (
                            f"{user_prompt}\n\n"
                            f"Your previous output failed validation with error: {parse_exc}\n"
                            "Return ONLY the corrected valid JSON object."
                        )
                        continue
                    break  # Exhausted 1 repair retry; fail over to next provider

                # Cache validated result (flush only; controller commits)
                if db is not None and self._settings.LLM_CACHE_ENABLED:
                    async with budget.db_lock:
                        existing_cache = await db.execute(
                            select(LLMResponseCache).where(LLMResponseCache.prompt_hash == prompt_hash)
                        )
                        if existing_cache.scalars().first() is None:
                            db.add(
                                LLMResponseCache(
                                    prompt_hash=prompt_hash,
                                    provider=provider.name,
                                    model=provider.model,
                                    prompt_version=prompt_version,
                                    schema_name=schema_name,
                                    response_json=validated_dict,
                                    tokens_in=total_tok_in,
                                    tokens_out=total_tok_out,
                                )
                            )
                            await db.flush()

                return LLMCallResult(
                    parsed=validated_dict,
                    provider=provider.name,
                    model=provider.model,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    cache_hit=False,
                    tokens_in=total_tok_in,
                    tokens_out=total_tok_out,
                    latency_ms=total_latency_ms,
                    status="OK",
                )

        return LLMCallResult(
            parsed=None,
            provider=last_provider,
            model=last_model,
            prompt_version=prompt_version,
            prompt_hash=prompt_hash,
            cache_hit=False,
            tokens_in=total_tok_in,
            tokens_out=total_tok_out,
            latency_ms=total_latency_ms,
            status=last_status,
            error_message=last_error,
        )
