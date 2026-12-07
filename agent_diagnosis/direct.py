"""The direct command: the direct-model baseline, with one model request.

Sends the same rendered evidence as the diagnose command with a short plain
request (see direct_prompt.py) and saves the answer unchanged. There is no
schema, parsing, or citation checking: the answer is scored by people with the
evaluation rubric. It shares the request ledger, budget, size limit, and
output-path protections with diagnose and review.

Outputs: request.json, raw_response.txt, answer.md (the model's text, verbatim;
only when the response completed), run.json. A dry run writes only
request.json and run.json and makes no network request.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import Config, redact_url
from .diagnose import (DURATION_NOTE, EXIT_API_ERROR, EXIT_INVALID_RESPONSE, EXIT_OK,
                       EXIT_REJECTED, DiagnoseInputError, _append_ledger, _check_paths,
                       _ledger_count, _now, _sha256, _write_bytes_atomic, default_client_factory,
                       estimate_tokens)
from .client import parse_chat_response
from .direct_prompt import DIRECT_PROMPT_VERSION, build_direct_messages
from .indexer import write_json_atomic
from .prompt import prompt_chars
from .verifier import EvidenceIndex, VerifyInputError, load_json_file

OUT_REQUEST = "request.json"
OUT_RAW = "raw_response.txt"
OUT_ANSWER = "answer.md"
OUT_META = "run.json"
ALL_OUTPUTS = (OUT_REQUEST, OUT_RAW, OUT_ANSWER, OUT_META)
DRY_RUN_OUTPUTS = {OUT_REQUEST, OUT_META}


def run_direct(index_path, output_dir, *, dry_run: bool, config: Config,
               client_factory=default_client_factory, overwrite: bool = False,
               stdout=None, stderr=None) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    def say(msg=""):
        print(msg, file=stdout)

    def fail(msg, code):
        print(f"error: {msg}", file=stderr)
        return code

    index_path, out_dir = Path(index_path), Path(output_dir)
    try:
        index_data = load_json_file(index_path, "index")
        index = EvidenceIndex(index_data, label=f"index {index_path}")
        _check_paths(index_path, out_dir, index, config, overwrite, outputs=ALL_OUTPUTS,
                     dry_run_outputs=DRY_RUN_OUTPUTS)
    except (VerifyInputError, DiagnoseInputError) as exc:
        return fail(str(exc), EXIT_REJECTED)
    index_sha = _sha256(index_path.read_bytes())

    messages = build_direct_messages(index, index_data)
    body = {"model": config.model, "messages": messages,
            "max_tokens": config.max_output_tokens, "stream": False}
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    chars = prompt_chars(messages)
    missing = config.missing()
    oversized = config.max_prompt_chars is not None and chars > config.max_prompt_chars

    meta = {
        "tool": "python3 -m agent_diagnosis direct",
        "workflow": "direct-model baseline",
        "schema_version": 1,
        "direct_prompt_version": DIRECT_PROMPT_VERSION,
        "mode": "dry_run" if dry_run else "live",
        "started_at_utc": _now(),
        "index_path": str(index_path),
        "index_sha256": index_sha,
        "incident_dir": index.incident_dir,
        "evidence_files": [{"path": p, "sha256": f["sha256"], "lines": len(f["texts"])}
                           for p, f in sorted(index.files.items())],
        "model": config.model,
        "model_source": config.model_source,
        "base_url": redact_url(config.base_url),
        "config": config.public(),
        "prompt": {
            "chars": chars,
            "chars_by_role": {m["role"]: len(m["content"]) for m in messages},
            "request_body_bytes": len(body_bytes),
            "request_sha256": _sha256(body_bytes),
            "max_prompt_chars": config.max_prompt_chars,
            "within_limit": None if config.max_prompt_chars is None else not oversized,
        },
        "token_estimate": estimate_tokens(messages, config.tokenizer_path),
        "automatic_retries": 0,
        "api_calls": 0,
    }
    out_dir.mkdir(parents=True, exist_ok=True)

    def save_meta(status, code, **extra):
        meta.update(status=status, exit_code=code, finished_at_utc=_now(), **extra)
        write_json_atomic(meta, out_dir / OUT_META)

    if dry_run:
        write_json_atomic(body, out_dir / OUT_REQUEST)
        ready = not missing and not config.problems and not oversized
        save_meta("dry_run", EXIT_OK, live_run_ready=ready, missing_config=missing,
                  config_problems=config.problems)
        say("dry run: no API request was made")
        say(f"evidence: {len(index.files)} file(s) from {index.incident_dir}")
        say(f"prompt: {chars} characters; request body {len(body_bytes)} bytes")
        if config.max_prompt_chars is not None:
            say(f"prompt limit: {config.max_prompt_chars} characters -> "
                + ("EXCEEDED; a live run would be rejected" if oversized else "within limit"))
        for p in config.problems:
            say(f"invalid configuration: {p}")
        for m in missing:
            say(f"missing configuration for a live run: {m}")
        say(f"live run ready: {'yes' if ready else 'no'}")
        say(f"wrote {OUT_REQUEST}, {OUT_META} -> {out_dir}")
        return EXIT_OK

    if config.problems:
        return fail("invalid configuration: " + "; ".join(config.problems), EXIT_REJECTED)
    if missing:
        return fail("missing configuration: " + "; ".join(missing), EXIT_REJECTED)
    if oversized:
        return fail(f"prompt is {chars} characters, over the configured limit of "
                    f"{config.max_prompt_chars}; nothing was sent", EXIT_REJECTED)
    ledger = Path(config.ledger_path)
    try:
        used = _ledger_count(ledger)
    except DiagnoseInputError as exc:
        return fail(str(exc), EXIT_REJECTED)
    if used >= config.request_budget:
        return fail(f"request budget spent: {used} of {config.request_budget} live requests "
                    f"recorded in {ledger}", EXIT_REJECTED)

    for name in ALL_OUTPUTS:
        (out_dir / name).unlink(missing_ok=True)
    write_json_atomic(body, out_dir / OUT_REQUEST)
    _append_ledger(ledger, {"time_utc": _now(), "command": "direct", "index_sha256": index_sha,
                            "request_sha256": meta["prompt"]["request_sha256"],
                            "model": config.model, "output_dir": str(out_dir)})
    meta["request_budget"] = {"limit": config.request_budget, "used_including_this": used + 1}

    client = client_factory(config)
    meta["api_calls"] = 1
    raw = client.send(body)
    _write_bytes_atomic(raw.body, out_dir / OUT_RAW)
    meta.update(request_duration_s=round(raw.duration_s, 3), request_duration_note=DURATION_NOTE,
                http_status=raw.http_status, raw_response_sha256=_sha256(raw.body))

    if raw.error or raw.http_status is None or not 200 <= raw.http_status < 300:
        detail = raw.error or f"HTTP status {raw.http_status}"
        save_meta("api_error", EXIT_API_ERROR, errors=[detail])
        return fail(f"API request failed: {detail}; raw response saved", EXIT_API_ERROR)

    chat = parse_chat_response(raw.body)
    meta.update(usage=chat.usage, usage_note="as returned by the API; null when not returned",
                finish_reason=chat.finish_reason, response_model=chat.response_model)
    if chat.error:
        save_meta("invalid_response", EXIT_INVALID_RESPONSE, errors=[chat.error])
        return fail(f"model response could not be read: {chat.error}", EXIT_INVALID_RESPONSE)
    if chat.finish_reason == "length":
        # Kept only in raw_response.txt: a cut-off answer is not scored as complete.
        save_meta("invalid_response", EXIT_INVALID_RESPONSE,
                  errors=["finish_reason is 'length': the answer hit max_tokens and was cut off"])
        return fail("answer was cut off at max_tokens; raw response saved, no answer.md",
                    EXIT_INVALID_RESPONSE)
    (out_dir / OUT_ANSWER).write_text(chat.content, encoding="utf-8")
    save_meta("ok", EXIT_OK, scoring_note="Not checked automatically. Score answer.md with the "
                                          "evaluation rubric.")
    say(f"answer: {out_dir / OUT_ANSWER} (not displayed)")
    say(f"request duration: {meta['request_duration_s']} s (API request only)")
    return EXIT_OK
