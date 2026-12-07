"""Command-line interface: python3 -m agent_diagnosis <command> ..."""

from __future__ import annotations

import argparse
import sys

from .indexer import SUPPORTED_SUFFIXES, IndexBuildError, build_index, write_index
from .config import (ENV_MAX_OUTPUT_TOKENS, ENV_MAX_PROMPT_CHARS, ENV_MODEL, ENV_MODEL_FALLBACK,
                     ENV_REQUEST_BUDGET, load_config)
from .demo import DEFAULT_DIR as DEFAULT_DEMO_DIR, run_demo
from .diagnose import run_diagnose
from .direct import run_direct
from .preflight import PreflightInputError, run_preflight
from .indexer import write_json_atomic
from .review import run_review
from .verifier import VerifyInputError, check_output_path, verify_files, write_report

EXIT_OK = 0
EXIT_FILE_ERRORS = 1  # index written, but some files could not be indexed
EXIT_USAGE = 2


def _cmd_index(args: argparse.Namespace) -> int:
    try:
        index = build_index(args.incident_dir, include=args.include)
        out = write_index(index, args.output, args.incident_dir)
    except IndexBuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    for err in index["errors"]:
        print(f"error: {err['path']}: {err['error']}: {err['detail']}", file=sys.stderr)
    for skip in index["skipped"]:
        print(f"skipped: {skip['path']}: {skip['reason']}", file=sys.stderr)

    t = index["totals"]
    print(
        f"indexed {t['files_indexed']} file(s), {t['lines_indexed']} line(s), "
        f"{t['bytes_indexed']} byte(s); skipped {t['files_skipped']}; "
        f"errors {t['files_with_errors']} -> {out}"
    )
    return EXIT_FILE_ERRORS if index["errors"] else EXIT_OK


# verify exit codes
EXIT_ALL_MATCH = 0
EXIT_SOME_FAILED = 1
EXIT_BAD_INPUT = 2
EXIT_NO_CITATIONS = 3


def _cmd_verify(args: argparse.Namespace) -> int:
    try:
        report, index = verify_files(args.index, args.citations)
        check_output_path(args.output, index, args.index, args.citations)
        out = write_report(report, args.output)
    except VerifyInputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT

    s = report["summary"]
    if report["status"] == "no_citations":
        print(f"no citations: the citations list is empty -> {out}")
        return EXIT_NO_CITATIONS
    for r in report["results"]:
        if not r["quote_match"]:
            print(f"FAIL [{r['position']}] id={r['id']!r}: {r['status']}: {r['reason']}")
    print(f"quote match: {s['matched']}/{s['total']} citation(s) matched, "
          f"{s['failed']} failed -> {out}")
    return EXIT_ALL_MATCH if s["failed"] == 0 else EXIT_SOME_FAILED


def _cmd_demo(args: argparse.Namespace) -> int:
    return run_demo(args.example_dir or DEFAULT_DEMO_DIR)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m agent_diagnosis")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "index",
        help="index an incident directory's evidence files",
        description=(
            "Record each evidence file's path, SHA-256, size, and 1-based lines. "
            f"Supported types: {', '.join(SUPPORTED_SUFFIXES)}. Symbolic links are skipped."
        ),
    )
    p.add_argument("incident_dir", help="directory containing the incident's evidence")
    p.add_argument("--output", "-o", required=True, help="path of the JSON index to write")
    p.add_argument("--include", action="append", metavar="RELPATH",
                   help="index only this file (relative to incident_dir); repeat for each "
                        "file. Use it to take one case from a shared directory without "
                        "copying: other files there are neither read nor listed")
    p.set_defaults(func=_cmd_index)

    v = sub.add_parser(
        "verify",
        help="quote-match citations against an evidence index",
        description=(
            "Check that each citation's quote occurs verbatim in the cited lines of the "
            "indexed source. This does not judge whether the quote supports a claim. "
            "Exit codes: 0 all matched, 1 some failed, 2 unusable input, 3 no citations."
        ),
    )
    v.add_argument("index", help="index JSON written by the 'index' command")
    v.add_argument("citations", help="JSON object with a 'citations' list")
    v.add_argument("--output", "-o", required=True, help="path of the JSON report to write")
    v.set_defaults(func=_cmd_verify)

    m = sub.add_parser(
        "demo",
        help="offline quote-match demo on a small synthetic incident",
        description=(
            "Index examples/synthetic-demo/incident in memory and quote-match the citations "
            "in examples/synthetic-demo/citations.json. All demo data is invented. No network "
            "access; no files written. Exit codes: 0 results as expected, 1 unexpected "
            "result, 2 unusable demo files."
        ),
    )
    m.add_argument("--example-dir", default=None,
                   help="alternative demo directory with incident/ and citations.json")
    m.set_defaults(func=_cmd_demo)

    d = sub.add_parser(
        "diagnose",
        help="generate an evidence-cited diagnosis with one model request",
        description=(
            "Build a prompt from an evidence index, make one request to the course model API, "
            "validate the structured diagnosis, quote-match its citations, and write a Markdown "
            "report. --dry-run prepares the prompt without any network request. Exit codes: "
            "0 ok, 1 citation failures, 2 rejected before sending (input, configuration, size, "
            "budget), 3 unusable model response, 4 API request failed."
        ),
    )
    d.add_argument("index", help="index JSON written by the 'index' command")
    _add_request_options(d)
    d.set_defaults(func=_cmd_diagnose)

    r = sub.add_parser(
        "review",
        help="AI evidence review of an existing diagnosis, with one model request",
        description=(
            "Judge every field of an existing diagnosis against the indexed evidence with one "
            "model request, quote-match the reviewer's citations, and write an annotated "
            "report. The diagnosis directory is only read. --dry-run makes no network "
            "request. Exit codes: 0 every field reviewed and every reviewer citation matched "
            "(this says nothing about diagnostic correctness), 1 unresolved fields or citation "
            "failures, 2 rejected before sending, 3 unusable response, 4 API request failed."
        ),
    )
    t = sub.add_parser(
        "direct",
        help="direct-model baseline: the same evidence with a short plain request",
        description=(
            "Send the same rendered evidence as 'diagnose' with a short plain request and save "
            "the answer verbatim to answer.md (not displayed). No schema or citation checks: "
            "answers are scored with the evaluation rubric. --dry-run makes no network "
            "request. Exit codes: 0 answer saved (or dry run), 2 rejected before sending, "
            "3 unusable or cut-off response, 4 API request failed."
        ),
    )
    t.add_argument("index", help="index JSON written by the 'index' command")
    _add_request_options(t)
    t.set_defaults(func=_cmd_direct)

    r.add_argument("index", help="index JSON the diagnosis was generated from")
    r.add_argument("diagnosis_dir", help="output directory of a diagnose run (read only)")
    _add_request_options(r)
    r.set_defaults(func=_cmd_review)
    f = sub.add_parser(
        "preflight",
        help="offline check that a prepared request contains only the case evidence",
        description=(
            "Check a dry-run request.json against its index: exactly the indexed files, "
            "verbatim evidence, no forbidden strings outside the evidence, no lines from "
            "protected files (notes, reference answers), and no API key. No network access. "
            "Exit codes: 0 all checks passed, 1 a check failed, 2 unusable input."
        ),
    )
    f.add_argument("request", help="request.json from a dry run")
    f.add_argument("index", help="index JSON the request was built from")
    f.add_argument("--forbid-string", action="append", default=[], metavar="TEXT",
                   help="text that must not appear outside the evidence (repeatable)")
    f.add_argument("--forbid-strings-file", metavar="PATH",
                   help="JSON list of forbidden strings")
    f.add_argument("--forbid-file", action="append", default=[], metavar="PATH",
                   help="file whose lines must not appear in the request (repeatable)")
    f.add_argument("--output", "-o", required=True, help="path of the JSON report to write")
    f.set_defaults(func=_cmd_preflight)
    return parser


def _cmd_preflight(args: argparse.Namespace) -> int:
    strings = list(args.forbid_string)
    try:
        if args.forbid_strings_file:
            import json
            with open(args.forbid_strings_file, encoding="utf-8") as fh:
                extra = json.load(fh)
            if not isinstance(extra, list) or not all(isinstance(x, str) for x in extra):
                raise PreflightInputError("--forbid-strings-file must hold a JSON list of strings")
            strings += extra
        report = run_preflight(args.request, args.index, forbid_strings=strings,
                               forbid_files=args.forbid_file)
    except (PreflightInputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    write_json_atomic(report, args.output)
    for name, c in report["checks"].items():
        print(f"{'ok  ' if c['ok'] else 'FAIL'} {name}")
    fs = report["checks"]["forbidden_strings"]
    for h in fs["hits"]:
        print(f"  outside evidence: {h['string']!r} x{h['occurrences_outside_evidence']}")
    for n in fs["in_case_evidence"]:
        print(f"  note: {n['string']!r} occurs {n['occurrences_in_case_evidence']}x inside the case's own files")
    print(f"preflight {'passed' if report['ok'] else 'FAILED'} -> {args.output}")
    return 0 if report["ok"] else 1


def _add_request_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--output-dir", required=True, help="directory for the run's outputs")
    p.add_argument("--dry-run", action="store_true",
                   help="prepare and measure the prompt; make no API request")
    p.add_argument("--overwrite", action="store_true",
                   help="replace results already in --output-dir")
    p.add_argument("--model", help=f"model id (default: ${ENV_MODEL} or ${ENV_MODEL_FALLBACK})")
    p.add_argument("--max-prompt-chars", type=int, help=f"default: ${ENV_MAX_PROMPT_CHARS}")
    p.add_argument("--max-output-tokens", type=int, help=f"default: ${ENV_MAX_OUTPUT_TOKENS}")
    p.add_argument("--request-budget", type=int, help=f"default: ${ENV_REQUEST_BUDGET}")
    p.add_argument("--timeout-s", type=float, help="request timeout (default: 300)")


def _config_from_args(args: argparse.Namespace):
    return load_config(
        model=args.model, max_prompt_chars=args.max_prompt_chars,
        max_output_tokens=args.max_output_tokens, request_budget=args.request_budget,
        timeout_s=args.timeout_s,
    )


def _cmd_diagnose(args: argparse.Namespace) -> int:
    return run_diagnose(args.index, args.output_dir, dry_run=args.dry_run,
                        config=_config_from_args(args), overwrite=args.overwrite)


def _cmd_direct(args: argparse.Namespace) -> int:
    return run_direct(args.index, args.output_dir, dry_run=args.dry_run,
                      config=_config_from_args(args), overwrite=args.overwrite)


def _cmd_review(args: argparse.Namespace) -> int:
    return run_review(args.index, args.diagnosis_dir, args.output_dir, dry_run=args.dry_run,
                      config=_config_from_args(args), overwrite=args.overwrite)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
