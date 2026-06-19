# Inspector

Automates a recurring browser check: load a site, run a JS snippet in
the page (same as pasting into the devtools console), reload, and
report on a specific outgoing network request — by default
`https://global.prod.uidapi.com/v2/token/client-generate`.

The browser runs in a Node-hosted Playwright server. A Python CLI
connects to that server over WebSocket and drives the check.

```
inspector/
  server/      # Node.js — Playwright run-server (the browser)
  inspector/   # Python  — the check CLI
  snippets/    # JS snippets the inspector runs in the page
```

## Setup

### 1. Browser server (Node)

```bash
cd server
npm install
npm run install-browser   # downloads Chromium for Playwright
npm start                 # ws://localhost:4242/
```

Leave it running.

### 2. Inspector (Python, separate terminal)

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1     # PowerShell
# or: source .venv/bin/activate   # bash

pip install -r inspector/requirements.txt
```

## Run a check

```bash
python -m inspector \
  --url https://example.com \
  --snippet snippets/example.js
```

`--wait-for` defaults to the UID API client-generate endpoint. Override
to watch a different request. Other flags: `--server`, `--timeout`,
`--nav-timeout`, `--report`. See `python -m inspector --help`.

### Output

Stdout shows a colored summary:

```
[inspector] https://example.com
  watching: global.prod.uidapi.com/v2/token/client-generate
  page_load        OK  1234 ms
  snippet          OK  12 ms
  reload           OK  980 ms
  watched_request  ERR HTTP 403 Forbidden

  verdict: FAIL
```

A machine-readable JSON report is also written to `report.json` (or
the path given to `--report`).

Exit code: `0` if the watched request returned 2xx, `1` otherwise.

## Notes

- `wait_until="load"` on `page.goto` / `page.reload` waits for the
  window `load` event — same condition the manual check uses.
- The watched request listener is registered *before* reload, so the
  request fired during/after navigation is observed regardless of
  timing.
- Network-level failures (DNS, blocked, CORS) are caught via
  `requestfailed` and reported as a failed watched-request step even
  though no `Response` exists.
