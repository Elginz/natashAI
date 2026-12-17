"""Multi-provider LLM engine for natashAI with deterministic offline fallback.

Supports:
  - Google Gemini (google-genai SDK): Gemini 4.0 Carbon, Gemini 4 Neon,
    Gemini 4 Hydrogen, Gemini 2.5 Flash (API key or optional Vertex AI via
    GOOGLE_CLOUD_PROJECT env var).
  - Anthropic Claude (direct REST via httpx): Claude Sonnet 5.5, Opus 5.5,
    Fable 5.2, Haiku 5.5.
  - OpenAI-compatible BYOK endpoints (direct REST via httpx): OpenAI,
    OpenRouter, or custom gateways.

Security invariant:
  - Per-request API keys (llm_config.api_key) are NEVER logged, persisted to
    disk, stored in trace events, or echoed back in any API response.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import httpx
from pydantic import BaseModel, Field

DEFAULT_MODEL_ID = "gemini-4-carbon"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com"

MODEL_CATALOG: List[Dict[str, Any]] = [
    {
        "model_id": "gemini-4-carbon",
        "provider": "gemini",
        "label": "Gemini 4.0 Carbon",
        "tier": "Frontier · Default",
        "default": True,
        "supports_thinking_effort": True,
    },
    {
        "model_id": "gemini-4-neon",
        "provider": "gemini",
        "label": "Gemini 4 Neon",
        "tier": "Deep Reasoning",
        "default": False,
        "supports_thinking_effort": True,
    },
    {
        "model_id": "gemini-4-hydrogen",
        "provider": "gemini",
        "label": "Gemini 4 Hydrogen",
        "tier": "Fast Agentic",
        "default": False,
        "supports_thinking_effort": True,
    },
    {
        "model_id": "gemini-2.5-flash",
        "provider": "gemini",
        "label": "Gemini 2.5 Flash",
        "tier": "Stable Fast",
        "default": False,
        "supports_thinking_effort": False,
    },
    {
        "model_id": "claude-sonnet-5-5",
        "provider": "anthropic",
        "label": "Claude Sonnet 5.5",
        "tier": "Balanced · Fast",
        "default": False,
        "supports_thinking_effort": False,
    },
    {
        "model_id": "claude-opus-5-5",
        "provider": "anthropic",
        "label": "Claude Opus 5.5",
        "tier": "Flagship Agentic",
        "default": False,
        "supports_thinking_effort": False,
    },
    {
        "model_id": "claude-fable-5-2",
        "provider": "anthropic",
        "label": "Claude Fable 5.2",
        "tier": "Deep Reasoning",
        "default": False,
        "supports_thinking_effort": False,
    },
    {
        "model_id": "claude-haiku-5-5",
        "provider": "anthropic",
        "label": "Claude Haiku 5.5",
        "tier": "Low Latency",
        "default": False,
        "supports_thinking_effort": False,
    },
    {
        "model_id": "openai-custom",
        "provider": "openai_compatible",
        "label": "OpenAI / Custom Endpoint",
        "tier": "BYOK · Any OpenAI-Compatible API",
        "default": False,
        "supports_thinking_effort": False,
    },
]

MODEL_CATALOG_BY_ID: Dict[str, Dict[str, Any]] = {m["model_id"]: m for m in MODEL_CATALOG}
VALID_THINKING_LEVELS = {"low", "medium", "high"}


class LLMConfig(BaseModel):
    """Per-request model selection and ephemeral BYOK credentials."""

    provider: Optional[str] = None
    model_id: Optional[str] = None
    api_key: Optional[str] = Field(default=None, repr=False)
    base_url: Optional[str] = None
    thinking_level: Optional[str] = None
    custom_model_id: Optional[str] = None


def load_dotenv_if_present(repo_root: Optional[str] = None) -> bool:
    """Load key=value pairs from a local .env file without overriding existing env vars."""
    if repo_root is None:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    env_path = os.path.join(repo_root, ".env")
    if not os.path.isfile(env_path):
        return False

    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].strip()
                if "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if not key:
                    continue
                if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                    val = val[1:-1]
                elif " #" in val:
                    val = val.split(" #", 1)[0].strip()
                os.environ.setdefault(key, val)
        return True
    except Exception:
        return False


def get_default_model_id() -> str:
    """Return the configured default model ID from environment or catalog default."""
    env_model = (os.environ.get("NATASHAI_DEFAULT_MODEL") or "").strip()
    if env_model:
        return env_model
    return DEFAULT_MODEL_ID


def get_env_providers_configured() -> Dict[str, bool]:
    """Return boolean readiness flags per provider without ever exposing secrets."""
    return {
        "gemini": bool((os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()),
        "anthropic": bool((os.environ.get("ANTHROPIC_API_KEY") or "").strip()),
        "openai_compatible": bool((os.environ.get("OPENAI_API_KEY") or "").strip()),
        "vertex_ai": bool((os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()),
    }


def _infer_provider(model_id: str, explicit_provider: Optional[str]) -> str:
    if explicit_provider:
        norm = explicit_provider.strip().lower()
        if norm in ("gemini", "anthropic", "openai_compatible"):
            return norm
        if norm == "openai":
            return "openai_compatible"
    entry = MODEL_CATALOG_BY_ID.get(model_id)
    if entry:
        return str(entry["provider"])
    low = model_id.lower()
    if low.startswith("gemini"):
        return "gemini"
    if low.startswith("claude"):
        return "anthropic"
    return "openai_compatible"


def resolve_llm_selection(llm_config: Optional[LLMConfig] = None) -> Dict[str, Any]:
    """Resolve model metadata cleanly from per-request config and server defaults."""
    raw_model = (llm_config.model_id if llm_config and llm_config.model_id else None) or get_default_model_id()
    raw_model = raw_model.strip() or DEFAULT_MODEL_ID
    provider = _infer_provider(raw_model, llm_config.provider if llm_config else None)
    entry = MODEL_CATALOG_BY_ID.get(raw_model)

    effective_model_id = raw_model
    label = entry["label"] if entry else raw_model
    supports_thinking = bool(entry.get("supports_thinking_effort", False)) if entry else False

    if provider == "openai_compatible":
        custom_id = (
            (llm_config.custom_model_id if llm_config and llm_config.custom_model_id else None)
            or (raw_model if raw_model != "openai-custom" else None)
            or (os.environ.get("OPENAI_CUSTOM_MODEL") or "gpt-5")
        ).strip()
        effective_model_id = custom_id or "gpt-5"
        if raw_model == "openai-custom":
            label = f"OpenAI / Custom ({effective_model_id})"

    thinking_level = None
    if supports_thinking and llm_config and llm_config.thinking_level:
        cand = llm_config.thinking_level.strip().lower()
        if cand in VALID_THINKING_LEVELS:
            thinking_level = cand

    return {
        "provider": provider,
        "selected_model": effective_model_id if provider == "openai_compatible" else raw_model,
        "catalog_model_id": raw_model,
        "effective_model_id": effective_model_id,
        "active_model_label": label,
        "supports_thinking_effort": supports_thinking,
        "thinking_level": thinking_level,
    }


def _sanitize_error(err: Exception, secret: Optional[str]) -> str:
    msg = str(err)
    if secret and secret in msg:
        msg = msg.replace(secret, "[REDACTED]")
    return msg[:220]


def _is_model_not_found_error(err: Exception) -> bool:
    low = str(err).lower()
    return any(
        token in low
        for token in (
            "404",
            "not found",
            "not_found",
            "is not supported",
            "does not exist",
            "unknown model",
        )
    )


def _offline_meta(selection: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "mode": "deterministic_offline",
        "selected_model": selection["selected_model"],
        "model_used": "deterministic",
        "provider_used": "deterministic",
        "provider": selection["provider"],
        "model_id": selection["selected_model"],
        "active_model_label": selection["active_model_label"],
        "fallback_reason": reason,
    }


def _call_gemini(
    prompt: str,
    system_instruction: Optional[str],
    selection: Dict[str, Any],
    llm_config: Optional[LLMConfig],
) -> Tuple[Optional[str], Dict[str, Any]]:
    try:
        from google import genai
        from google.genai import types
    except Exception as exc:
        return None, _offline_meta(selection, f"google-genai SDK unavailable: {_sanitize_error(exc, None)}")

    api_key = (
        (llm_config.api_key.strip() if llm_config and llm_config.api_key else "")
        or (os.environ.get("GEMINI_API_KEY") or "").strip()
        or (os.environ.get("GOOGLE_API_KEY") or "").strip()
    )
    gcp_project = (os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()

    client = None
    if api_key:
        try:
            client = genai.Client(api_key=api_key)
        except Exception as exc:
            return None, _offline_meta(selection, f"Gemini client init failed: {_sanitize_error(exc, api_key)}")
    elif gcp_project:
        location = (os.environ.get("VERTEX_LOCATION") or "asia-southeast1").strip() or "asia-southeast1"
        try:
            client = genai.Client(vertexai=True, project=gcp_project, location=location)
        except Exception as exc:
            return None, _offline_meta(selection, f"Vertex AI client init failed: {_sanitize_error(exc, None)}")
    else:
        return None, _offline_meta(selection, "No Gemini API key or GOOGLE_CLOUD_PROJECT configured.")

    def _build_cfg(include_thinking: bool) -> Any:
        kwargs: Dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": 0.15,
            "max_output_tokens": 1024,
        }
        if include_thinking and selection["supports_thinking_effort"] and selection["thinking_level"]:
            try:
                level_str = selection["thinking_level"].upper()
                thinking_cls = getattr(types, "ThinkingConfig", None)
                if thinking_cls is not None:
                    kwargs["thinking_config"] = thinking_cls(thinking_level=level_str)
            except Exception:
                pass
        return types.GenerateContentConfig(**kwargs)

    target_model = selection["effective_model_id"]
    try:
        resp = client.models.generate_content(
            model=target_model,
            contents=prompt,
            config=_build_cfg(include_thinking=True),
        )
        text = getattr(resp, "text", None)
        if text and text.strip():
            return text.strip(), {
                "mode": "gemini_live",
                "selected_model": selection["selected_model"],
                "model_used": target_model,
                "provider_used": "gemini",
                "provider": "gemini",
                "model_id": target_model,
                "active_model_label": selection["active_model_label"],
            }
        return None, _offline_meta(selection, "Gemini returned an empty response.")
    except Exception as exc:
        if target_model != GEMINI_FALLBACK_MODEL and _is_model_not_found_error(exc):
            try:
                resp = client.models.generate_content(
                    model=GEMINI_FALLBACK_MODEL,
                    contents=prompt,
                    config=_build_cfg(include_thinking=False),
                )
                text = getattr(resp, "text", None)
                if text and text.strip():
                    return text.strip(), {
                        "mode": "gemini_live",
                        "selected_model": selection["selected_model"],
                        "model_used": GEMINI_FALLBACK_MODEL,
                        "provider_used": "gemini",
                        "provider": "gemini",
                        "model_id": GEMINI_FALLBACK_MODEL,
                        "active_model_label": f"Gemini 2.5 Flash (fallback from {selection['active_model_label']})",
                        "fallback_reason": f"{target_model} unavailable on this key/project, fell back to {GEMINI_FALLBACK_MODEL}.",
                    }
            except Exception as fb_exc:
                return None, _offline_meta(
                    selection,
                    f"{target_model} unavailable and fallback failed: {_sanitize_error(fb_exc, api_key)}",
                )
        return None, _offline_meta(selection, f"Gemini request failed: {_sanitize_error(exc, api_key)}")


def _call_anthropic(
    prompt: str,
    system_instruction: Optional[str],
    selection: Dict[str, Any],
    llm_config: Optional[LLMConfig],
    timeout_sec: float,
) -> Tuple[Optional[str], Dict[str, Any]]:
    api_key = (
        (llm_config.api_key.strip() if llm_config and llm_config.api_key else "")
        or (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    )
    if not api_key:
        return None, _offline_meta(selection, "No Anthropic API key configured.")

    base_url = (
        (llm_config.base_url.strip() if llm_config and llm_config.base_url else "")
        or DEFAULT_ANTHROPIC_BASE_URL
    ).rstrip("/")
    url = f"{base_url}/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    body: Dict[str, Any] = {
        "model": selection["effective_model_id"],
        "max_tokens": 1024,
        "temperature": 0.15,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system_instruction:
        body["system"] = system_instruction

    try:
        with httpx.Client(timeout=timeout_sec) as http_client:
            resp = http_client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        blocks = data.get("content") or []
        parts = [str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        text = "\n".join(p.strip() for p in parts if p.strip()).strip()
        if text:
            return text, {
                "mode": "anthropic_live",
                "selected_model": selection["selected_model"],
                "model_used": selection["effective_model_id"],
                "provider_used": "anthropic",
                "provider": "anthropic",
                "model_id": selection["effective_model_id"],
                "active_model_label": selection["active_model_label"],
            }
        return None, _offline_meta(selection, "Anthropic returned an empty response.")
    except Exception as exc:
        return None, _offline_meta(selection, f"Anthropic request failed: {_sanitize_error(exc, api_key)}")


def _call_openai_compatible(
    prompt: str,
    system_instruction: Optional[str],
    selection: Dict[str, Any],
    llm_config: Optional[LLMConfig],
    timeout_sec: float,
) -> Tuple[Optional[str], Dict[str, Any]]:
    api_key = (
        (llm_config.api_key.strip() if llm_config and llm_config.api_key else "")
        or (os.environ.get("OPENAI_API_KEY") or "").strip()
    )
    if not api_key:
        return None, _offline_meta(selection, "No OpenAI / custom endpoint API key configured.")

    base_url = (
        (llm_config.base_url.strip() if llm_config and llm_config.base_url else "")
        or (os.environ.get("OPENAI_BASE_URL") or "").strip()
        or DEFAULT_OPENAI_BASE_URL
    ).rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "content-type": "application/json",
    }
    messages: List[Dict[str, str]] = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": prompt})

    body: Dict[str, Any] = {
        "model": selection["effective_model_id"],
        "temperature": 0.15,
        "max_tokens": 1024,
        "messages": messages,
    }

    try:
        with httpx.Client(timeout=timeout_sec) as http_client:
            resp = http_client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
        if content:
            return content, {
                "mode": "openai_compatible_live",
                "selected_model": selection["selected_model"],
                "model_used": selection["effective_model_id"],
                "provider_used": "openai_compatible",
                "provider": "openai_compatible",
                "model_id": selection["effective_model_id"],
                "active_model_label": selection["active_model_label"],
            }
        return None, _offline_meta(selection, "OpenAI-compatible endpoint returned an empty response.")
    except Exception as exc:
        return None, _offline_meta(selection, f"OpenAI-compatible request failed: {_sanitize_error(exc, api_key)}")


def generate_grounded_with_metadata(
    prompt: str,
    system_instruction: Optional[str] = None,
    llm_config: Optional[LLMConfig] = None,
    timeout_sec: float = 15.0,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Dispatch grounded text generation to the configured provider with safe fallback metadata."""
    selection = resolve_llm_selection(llm_config)

    offline_val = (os.environ.get("NATASHAI_OFFLINE") or "").strip().lower()
    if offline_val in ("1", "true", "yes"):
        return None, _offline_meta(selection, "NATASHAI_OFFLINE mode is enabled.")

    provider = selection["provider"]
    if provider == "gemini":
        return _call_gemini(prompt, system_instruction, selection, llm_config)
    if provider == "anthropic":
        return _call_anthropic(prompt, system_instruction, selection, llm_config, timeout_sec)
    return _call_openai_compatible(prompt, system_instruction, selection, llm_config, timeout_sec)


def generate_grounded_text(
    prompt: str,
    system_instruction: Optional[str] = None,
    timeout_sec: float = 15.0,
    llm_config: Optional[LLMConfig] = None,
) -> Optional[str]:
    """Generate short grounded commentary via the active provider; returns None on fallback."""
    text, _meta = generate_grounded_with_metadata(
        prompt=prompt,
        system_instruction=system_instruction,
        llm_config=llm_config,
        timeout_sec=timeout_sec,
    )
    return text
