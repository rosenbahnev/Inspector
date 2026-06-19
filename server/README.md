# Playwright server

Runs Playwright as a WebSocket browser server. The Python inspector
connects to it remotely, so the inspector host never has to install a
Chromium binary.

## Setup

```bash
cd server
npm install
npm run install-browser   # downloads Chromium for Playwright
```

## Run

```bash
npm start
```

Listens on `ws://localhost:4242/`. Leave it running; the Python client
opens a connection per check.

## Notes

- Server is stateless. Each Python client gets its own browser context.
- `playwright run-server` is shipped by the `playwright` npm package
  and exposes the standard Playwright protocol — no custom JS lives
  here.
- **Version pinning matters.** The Playwright WebSocket protocol
  changes between minor releases. `package.json` and
  `inspector/requirements.txt` are pinned to the same version
  (currently `1.55.0`). If you bump one, bump the other and rerun
  `npm install` + `playwright install chromium` here.
- Launch flags (e.g. `--disable-blink-features=AutomationControlled`)
  cannot be passed through `run-server`. If a target site relies on
  that flag, we'll replace this with a tiny custom server.
