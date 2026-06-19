# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A two-process tool that automates a manual browser check: load a URL, run a JS
snippet in the page context (same as the devtools console), reload, then
report whether a specific outgoing request returned 2xx or an error. Default
watched request is `https://global.prod.uidapi.com/v2/token/client-generate`.

- **`server/`** — Node.js, runs `playwright run-server` and nothing else. No
  custom JS.
- **`inspector/`** — Python CLI. Connects to the server over WebSocket via
  `chromium.connect(ws_endpoint=...)` and drives the check. Never installs a
  Chromium binary locally.
- **`snippets/`** — `.js` files passed via `--snippet`. The CLI reads the
  file as a string and hands it to `page.evaluate`.

## Commands

```bash
# Browser server (one terminal, leave running)
cd server
npm install
npm run install-browser     # downloads Chromium
npm start                   # ws://localhost:4242/

# Inspector (separate terminal)
pip install -r inspector/requirements.txt
python -m inspector --url https://example.com --snippet snippets/example.js
```

Flags: `--wait-for` (substring of the watched request URL),
`--server` (ws endpoint), `--timeout` (watched-request wait, default 30s),
`--nav-timeout` (page-load timeout, default 30s), `--report` (JSON output
path). Exit code 0 on 2xx, 1 otherwise.

## Critical: version pinning

The Playwright WebSocket protocol changes between minor releases. A mismatch
produces a `428 Precondition Required` on `chromium.connect`. The Node and
Python sides are pinned to the **same exact version** (currently `1.55.0`):

- `server/package.json` → `"playwright": "1.55.0"`
- `inspector/requirements.txt` → `playwright==1.55.0`

When bumping, change both, then in `server/`: delete `node_modules` and
`package-lock.json`, run `npm install` + `npm run install-browser`. On the
Python side, `pip install -r inspector/requirements.txt --upgrade`.

## Check flow (`inspector/checker.py:run_check`)

The non-obvious ordering and error handling:

1. **`page.goto(url, wait_until="load")`** — waits for the window `load`
   event. On ad-heavy sites `load` often never fires because trackers keep
   the network busy. A `PlaywrightTimeoutError` here is **tolerated**: the
   step is marked `ok=True` with a `note`, and the run continues. Other
   navigation errors abort.

2. **`page.evaluate(snippet_source)`** — runs the user's JS in the page
   context. Any thrown error aborts the run.

3. **Reload + watched-request capture** — this is the subtle part:

   ```python
   async with page.expect_response(lambda r: wait_for in r.url, timeout=...):
       await page.reload(wait_until="load", timeout=nav_timeout)
   response = await resp_info.value
   ```

   `expect_response` is registered **before** `reload` so the request fired
   during navigation is observed regardless of timing. A `load`-event
   timeout from `reload` is tolerated the same way as step 1 — the
   listener keeps waiting for the watched request. A separate
   `page.on("requestfailed", ...)` listener catches network-level failures
   (DNS, CORS, blocked) that don't produce a `Response`.

4. **Response inspection** — status/status_text/body preview written to the
   `watched_request` step. `ok` is true iff `200 <= status < 300`.

The verdict (`report.ok`) is true iff every step's `ok` is true.

## Browser config that matters

`checker.py` sets `DESKTOP_UA` (Mac/Chrome 124 UA string) and a 1600×900
viewport on the context. UID API and similar identity systems treat
Playwright's default Linux UA as a bot signal, so the UA pin is load-bearing.

**Known limitation**: `playwright run-server` doesn't accept launch flags, so
`--disable-blink-features=AutomationControlled` can't be applied. If a target
site detects `navigator.webdriver` and blocks the watched request because of
it, replace `run-server` with a tiny custom Node server that calls
`chromium.launchServer({ args: [...] })`. The sibling project
`../presale-checks-main/checks/utils.py:34` shows the flag in use.

## Conventions

- Python is `async`-first (`playwright.async_api`). New check logic should
  also be async and live in `checker.py`.
- Step results use the `Step` dataclass; new structured fields go in
  `step.details` so they flow into the JSON report without CLI changes.
- New CLI options stay in `cli.py` argparse; defaults match the manual
  workflow (UID API endpoint, 30s timeouts).
- `--url` must include a scheme (`https://`). Playwright's `goto` rejects
  bare hostnames.
