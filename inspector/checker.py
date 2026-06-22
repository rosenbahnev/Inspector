"""Drive the remote Playwright browser through the check sequence."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from playwright.async_api import (
    Error as PlaywrightError,
    Request,
    Response,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)


DEFAULT_WAIT_FOR = "global.prod.uidapi.com/v2/token/client-generate"

# Real-browser UA. Playwright's default Chromium UA identifies as Linux,
# which UID API and many ad/identity systems treat as a bot signal.
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
DESKTOP_VIEWPORT = {"width": 1600, "height": 900}

_RESPONSE_BODY_PREVIEW_CHARS = 500


@dataclass
class Step:
    name: str
    ok: bool = False
    duration_ms: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "ok": self.ok}
        if self.duration_ms is not None:
            out["duration_ms"] = self.duration_ms
        out.update(self.details)
        return out


@dataclass
class Report:
    url: str
    wait_for: str
    timestamp: str
    server: str
    steps: list[Step] = field(default_factory=list)
    ok: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "wait_for": self.wait_for,
            "timestamp": self.timestamp,
            "server": self.server,
            "ok": self.ok,
            "steps": [s.to_dict() for s in self.steps],
        }


class _Timer:
    def __enter__(self) -> "_Timer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.elapsed_ms = int((time.perf_counter() - self._start) * 1000)


async def run_check(
    *,
    url: str,
    snippet_source: str,
    wait_for: str = DEFAULT_WAIT_FOR,
    server: str = "ws://localhost:4242/",
    timeout: float = 25.0,
    nav_timeout: float = 25.0,
) -> Report:
    """Run the four-step check and return a Report.

    Steps:
      1. connect + page_load (window load event)
      2. snippet
      3. reload + wait for the watched request
      4. extract the response
    """
    report = Report(
        url=url,
        wait_for=wait_for,
        timestamp=datetime.now(timezone.utc).isoformat(),
        server=server,
    )

    page_load = Step(name="page_load")
    snippet = Step(name="snippet")
    reload = Step(name="reload")
    watched = Step(name="watched_request")
    report.steps.extend([page_load, snippet, reload, watched])

    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.connect(ws_endpoint=server)
        except PlaywrightError as e:
            watched.details["error"] = f"connect failed: {e}"
            return report

        context = await browser.new_context(
            user_agent=DESKTOP_UA,
            viewport=DESKTOP_VIEWPORT,
        )
        page = await context.new_page()

        try:
            # 1. Load + window load.
            #
            # On many ad-heavy pages the `load` event never fires within a
            # reasonable window because background trackers keep the
            # network busy. DOMContentLoaded has already fired by then and
            # the page is usable, so we tolerate a load-event timeout:
            # record it and continue with the remaining steps.
            with _Timer() as t:
                try:
                    await page.goto(
                        url, wait_until="load", timeout=nav_timeout * 1000
                    )
                    page_load.ok = True
                except PlaywrightTimeoutError:
                    page_load.ok = True
                    page_load.details["note"] = (
                        f"load event did not fire within {nav_timeout:.0f}s; continuing"
                    )
                except PlaywrightError as e:
                    page_load.details["error"] = str(e)
                    return report
            page_load.duration_ms = t.elapsed_ms

            # 2. Run the snippet in the page context
            try:
                with _Timer() as t:
                    await page.evaluate(snippet_source)
                snippet.ok = True
                snippet.duration_ms = t.elapsed_ms
            except PlaywrightError as e:
                snippet.details["error"] = str(e)
                return report

            await asyncio.sleep(2)

            # 3. Reload + capture the watched request.
            #
            # expect_response must be set up *before* reload(), so that the
            # request fired during/after navigation is observed. We also wire
            # a requestfailed listener for the same URL — network-level errors
            # (DNS, CORS, blocked) don't produce a Response object.
            failed_request: dict[str, Any] = {}

            def on_request_failed(req: Request) -> None:
                if wait_for in req.url and not failed_request:
                    failed_request["url"] = req.url
                    failed_request["failure"] = req.failure
                    failed_request["method"] = req.method

            page.on("requestfailed", on_request_failed)

            response: Response | None = None
            reload_timer = _Timer()
            try:
                async with page.expect_response(
                    lambda r: wait_for in r.url,
                    timeout=timeout * 1000,
                ) as resp_info:
                    # Reload's load-event timeout is independent of the
                    # watched-request timeout. Like page_load above, we
                    # tolerate a load-event timeout here so a still-busy
                    # page doesn't hide a perfectly good watched request.
                    with reload_timer:
                        try:
                            await page.reload(
                                wait_until="load", timeout=nav_timeout * 1000
                            )
                            reload.ok = True
                        except PlaywrightTimeoutError:
                            reload.ok = True
                            reload.details["note"] = (
                                f"load event did not fire within {nav_timeout:.0f}s; continuing"
                            )
                        except PlaywrightError as e:
                            reload.details["error"] = str(e)
                    response = await resp_info.value
                reload.duration_ms = reload_timer.elapsed_ms
            except PlaywrightTimeoutError:
                # expect_response timed out: the watched request never fired.
                reload.duration_ms = reload_timer.elapsed_ms
                if failed_request:
                    watched.details["request_url"] = failed_request["url"]
                    watched.details["method"] = failed_request["method"]
                    watched.details["error"] = (
                        f"request failed: {failed_request['failure']}"
                    )
                else:
                    watched.details["error"] = (
                        f"no request to '{wait_for}' within {timeout:.0f}s"
                    )
                return report
            except PlaywrightError as e:
                reload.duration_ms = reload_timer.elapsed_ms
                if not reload.details.get("error"):
                    reload.details["error"] = str(e)
                return report

            # 4. Inspect the response
            assert response is not None
            watched.details["request_url"] = response.url
            watched.details["status"] = response.status
            watched.details["status_text"] = response.status_text
            try:
                body = await response.text()
                watched.details["response_body_preview"] = body[
                    :_RESPONSE_BODY_PREVIEW_CHARS
                ]
            except PlaywrightError:
                pass

            watched.ok = 200 <= response.status < 300
            if not watched.ok:
                watched.details["error"] = (
                    f"HTTP {response.status} {response.status_text}"
                )
        finally:
            try:
                await context.close()
            except PlaywrightError:
                pass
            try:
                await browser.close()
            except PlaywrightError:
                pass

    report.ok = all(s.ok for s in report.steps)
    return report
