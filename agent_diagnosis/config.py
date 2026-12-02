"""Configuration for the diagnose command, read from environment variables.

The course API settings follow the CS2680 assignments: an OpenAI-compatible
chat-completions endpoint at ``CS2680_BASE_URL`` (ending in ``/v1``) with a
Bearer key in ``CS2680_API_KEY``. Nothing here has a guessed default: the
base URL, model, and limits must be configured before a live run.

The API key is never printed, saved, or included in ``repr``.
"""

from __future__ import annotations

import os
import urllib.parse
from dataclasses import dataclass, field

ENV_BASE_URL = "CS2680_BASE_URL"
ENV_API_KEY = "CS2680_API_KEY"
ENV_MODEL = "AGENT_DIAGNOSIS_MODEL"
ENV_MODEL_FALLBACK = "CS2680_MODEL_STANDARD"  # the course starters' model variable
ENV_MAX_PROMPT_CHARS = "AGENT_DIAGNOSIS_MAX_PROMPT_CHARS"
ENV_MAX_OUTPUT_TOKENS = "AGENT_DIAGNOSIS_MAX_OUTPUT_TOKENS"
ENV_REQUEST_BUDGET = "AGENT_DIAGNOSIS_REQUEST_BUDGET"
ENV_LEDGER = "AGENT_DIAGNOSIS_LEDGER"
ENV_TIMEOUT_S = "AGENT_DIAGNOSIS_TIMEOUT_S"
ENV_TOKENIZER = "AGENT_DIAGNOSIS_TOKENIZER"

DEFAULT_TIMEOUT_S = 300.0  # REQUEST_TIMEOUT_S in the Assignment 2 client
DEFAULT_LEDGER = "data/raw/diagnosis-request-ledger.jsonl"


@dataclass
class Config:
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    model: str | None = None
    model_source: str | None = None
    max_prompt_chars: int | None = None
    max_output_tokens: int | None = None
    request_budget: int | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S
    ledger_path: str = DEFAULT_LEDGER
    tokenizer_path: str | None = None
    problems: list[str] = field(default_factory=list)  # invalid (not missing) values

    def missing(self) -> list[str]:
        """Settings a live run needs that are not configured."""
        out = []
        if not self.base_url:
            out.append(f"{ENV_BASE_URL} (course API base URL, ending in /v1)")
        if not self.api_key:
            out.append(f"{ENV_API_KEY} (course API key)")
        if not self.model:
            out.append(f"{ENV_MODEL} or {ENV_MODEL_FALLBACK} (model id), or --model")
        if self.max_prompt_chars is None:
            out.append(f"{ENV_MAX_PROMPT_CHARS} (largest prompt to send, in characters), "
                       "or --max-prompt-chars")
        if self.max_output_tokens is None:
            out.append(f"{ENV_MAX_OUTPUT_TOKENS} (max_tokens for the response), "
                       "or --max-output-tokens")
        if self.request_budget is None:
            out.append(f"{ENV_REQUEST_BUDGET} (total live requests allowed by the ledger), "
                       "or --request-budget")
        return out

    def public(self) -> dict:
        """Settings safe to print or save. The API key is reported only as set/not set."""
        return {
            "base_url": redact_url(self.base_url),
            "api_key": "set" if self.api_key else "not set",
            "model": self.model,
            "model_source": self.model_source,
            "max_prompt_chars": self.max_prompt_chars,
            "max_output_tokens": self.max_output_tokens,
            "request_budget": self.request_budget,
            "timeout_s": self.timeout_s,
            "ledger_path": self.ledger_path,
            "tokenizer_path": self.tokenizer_path,
            "automatic_retries": 0,
        }


def redact_url(url: str | None) -> str | None:
    """Drop any user:password@ part and query string from a URL before showing it."""
    if not url:
        return url
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def _positive_int(raw, name, problems):
    if raw is None or raw == "":
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        problems.append(f"{name} must be a positive integer")
        return None
    if value <= 0:
        problems.append(f"{name} must be a positive integer")
        return None
    return value


def load_config(env=None, *, model=None, max_prompt_chars=None, max_output_tokens=None,
                request_budget=None, timeout_s=None) -> Config:
    """Build a Config from env (default os.environ); keyword arguments override env."""
    env = os.environ if env is None else env
    problems: list[str] = []

    base_url = (env.get(ENV_BASE_URL) or "").strip() or None
    if base_url and urllib.parse.urlsplit(base_url).scheme not in ("http", "https"):
        problems.append(f"{ENV_BASE_URL} must start with http:// or https://")

    if model:
        model_value, model_source = model, "--model"
    elif env.get(ENV_MODEL):
        model_value, model_source = env[ENV_MODEL].strip(), ENV_MODEL
    elif env.get(ENV_MODEL_FALLBACK):
        model_value, model_source = env[ENV_MODEL_FALLBACK].strip(), ENV_MODEL_FALLBACK
    else:
        model_value, model_source = None, None

    def pick(override, name):
        return _positive_int(override if override is not None else env.get(name), name, problems)

    timeout_raw = timeout_s if timeout_s is not None else env.get(ENV_TIMEOUT_S)
    timeout = DEFAULT_TIMEOUT_S
    if timeout_raw not in (None, ""):
        try:
            timeout = float(timeout_raw)
            if timeout <= 0:
                raise ValueError
        except ValueError:
            problems.append(f"{ENV_TIMEOUT_S} must be a positive number of seconds")
            timeout = DEFAULT_TIMEOUT_S

    return Config(
        base_url=base_url,
        api_key=env.get(ENV_API_KEY) or None,
        model=model_value or None,
        model_source=model_source,
        max_prompt_chars=pick(max_prompt_chars, ENV_MAX_PROMPT_CHARS),
        max_output_tokens=pick(max_output_tokens, ENV_MAX_OUTPUT_TOKENS),
        request_budget=pick(request_budget, ENV_REQUEST_BUDGET),
        timeout_s=timeout,
        ledger_path=env.get(ENV_LEDGER) or DEFAULT_LEDGER,
        tokenizer_path=env.get(ENV_TOKENIZER) or None,
        problems=problems,
    )
