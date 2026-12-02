"""A replaceable chat-completions client.

The course API is OpenAI-compatible (the assignments call
``client.chat.completions.create`` with ``base_url`` and ``api_key``). This
module sends the same HTTP request, ``POST {base_url}/chat/completions`` with a
Bearer key, using only the standard library. It makes exactly one attempt:
no automatic retries and no redirects (so the key is never forwarded to
another host).

Anything with a ``send(request_body: dict) -> RawResponse`` method can stand in
for the real client, which is how the tests use a fake one.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol


@dataclass
class RawResponse:
    http_status: int | None  # None when no HTTP response arrived
    body: bytes              # the exact response body, b"" if none
    duration_s: float        # wall-clock time of the single request
    error: str | None = None  # transport or HTTP error, without secrets


class ChatClient(Protocol):
    def send(self, request_body: dict) -> RawResponse: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # surface 3xx as an HTTPError instead of following it


class OpenAICompatibleClient:
    """One POST to {base_url}/chat/completions per send(); never retries."""

    def __init__(self, base_url: str, api_key: str, timeout_s: float, opener=None):
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._opener = opener or urllib.request.build_opener(_NoRedirect)

    def __repr__(self) -> str:
        return f"OpenAICompatibleClient(url={self._url!r})"

    def send(self, request_body: dict) -> RawResponse:
        data = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {self._api_key}",
                "User-Agent": "agent-diagnosis/0.1",
            },
        )
        start = time.monotonic()
        try:
            with self._opener.open(req, timeout=self._timeout_s) as resp:
                body = resp.read()
                return RawResponse(resp.status, body, time.monotonic() - start)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read() or b""
            except OSError:
                body = b""
            return RawResponse(exc.code, body, time.monotonic() - start,
                               f"HTTP {exc.code} {exc.reason}")
        except urllib.error.URLError as exc:
            return RawResponse(None, b"", time.monotonic() - start,
                               f"request failed: {type(exc.reason).__name__}: {exc.reason}")
        except (TimeoutError, OSError) as exc:
            return RawResponse(None, b"", time.monotonic() - start,
                               f"request failed: {type(exc).__name__}: {exc}")


@dataclass
class ChatResult:
    content: str | None
    finish_reason: str | None
    usage: dict | None        # exactly as returned, or None if absent
    response_model: str | None
    error: str | None = None


def parse_chat_response(body: bytes) -> ChatResult:
    """Pull the assistant text, finish reason, and usage out of a response body."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return ChatResult(None, None, None, None, f"response body is not JSON: {exc}")
    if not isinstance(data, dict):
        return ChatResult(None, None, None, None, "response body is not a JSON object")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    model = data.get("model") if isinstance(data.get("model"), str) else None
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ChatResult(None, None, usage, model, "response has no choices")
    choice = choices[0]
    finish = choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        return ChatResult(None, finish, usage, model, "response message has no text content")
    return ChatResult(content, finish, usage, model)
