"""CLI entrypoint for the inspector."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .checker import DEFAULT_WAIT_FOR, Report, Step, run_check


# ANSI colors. Disabled when stdout isn't a TTY (e.g. piped to a file).
_USE_COLOR = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _USE_COLOR else text


def _green(s: str) -> str:
    return _c("32", s)


def _red(s: str) -> str:
    return _c("31", s)


def _dim(s: str) -> str:
    return _c("2", s)


def _format_step(step: Step) -> str:
    mark = _green("OK ") if step.ok else _red("ERR")
    parts = [f"  {step.name:<16} {mark}"]
    if step.duration_ms is not None:
        parts.append(_dim(f"{step.duration_ms} ms"))
    if "status" in step.details:
        status = step.details["status"]
        status_str = f"HTTP {status} {step.details.get('status_text', '')}".strip()
        parts.append(_green(status_str) if step.ok else _red(status_str))
    if "note" in step.details:
        parts.append(_dim(f"({step.details['note']})"))
    if "error" in step.details and not step.ok:
        parts.append(_red(step.details["error"]))
    return " ".join(parts)


def _print_report(report: Report) -> None:
    print(f"[inspector] {report.url}")
    print(f"  watching: {report.wait_for}")
    for step in report.steps:
        print(_format_step(step))
    print()
    verdict = _green("PASS") if report.ok else _red("FAIL")
    print(f"  verdict: {verdict}")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="inspector",
        description=(
            "Load a URL, run a JS snippet, reload, and report on a "
            "specific outgoing request."
        ),
    )
    p.add_argument("--url", required=True, help="URL to load")
    p.add_argument(
        "--snippet",
        required=True,
        type=Path,
        help="Path to a .js file to evaluate in the page",
    )
    p.add_argument(
        "--wait-for",
        default=DEFAULT_WAIT_FOR,
        help=f"Substring of the request URL to watch for (default: {DEFAULT_WAIT_FOR})",
    )
    p.add_argument(
        "--server",
        default="ws://localhost:4242/",
        help="Playwright server WebSocket endpoint (default: ws://localhost:4242/)",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=25.0,
        help="Seconds to wait for the watched request after reload (default: 25)",
    )
    p.add_argument(
        "--nav-timeout",
        type=float,
        default=25.0,
        help="Seconds for page navigation timeout (default: 25)",
    )
    p.add_argument(
        "--report",
        type=Path,
        default=Path("report.json"),
        help="Path to write JSON report (default: report.json)",
    )
    return p.parse_args(argv)


async def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        snippet_source = args.snippet.read_text(encoding="utf-8")
    except OSError as e:
        print(_red(f"error: cannot read snippet {args.snippet}: {e}"))
        return 2

    report = await run_check(
        url=args.url,
        snippet_source=snippet_source,
        wait_for=args.wait_for,
        server=args.server,
        timeout=args.timeout,
        nav_timeout=args.nav_timeout,
    )

    _print_report(report)

    try:
        args.report.write_text(
            json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        print(_dim(f"  report:  {args.report}"))
    except OSError as e:
        print(_red(f"error: cannot write report {args.report}: {e}"))
        return 2

    return 0 if report.ok else 1
