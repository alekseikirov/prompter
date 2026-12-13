# Prompter

Web teleprompter for reading a script from a second phone placed next to the camera, plus a phone remote.
Live at https://alekseikirov.github.io/prompter/ (GitHub Pages, branch `main`, root). Pushing to `main` deploys in 1–2 minutes.

UI language is Russian. The owner is a product/UX designer: match visual details precisely (spacing, sizes in px) and keep the Figma-based look.

## Files

- `index.html` — the whole prompter app (editor + reading screen + dialogs), one self-contained file: CSS + HTML + one inline script.
- `remote.html` — the phone remote. Opened via QR code / link `remote.html#<topic>`.
- `config.js` — `window.PROMPTER_SERVER`, the server address (used by both pages; empty = no remote and no sync). Network-first in the service worker.
- `server/` — Node server, deployed on Railway at https://prompter-production-ac553d49.up.railway.app (project `independent-perfection`, service `prompter`, root dir `server`, Postgres; `GET /health` shows the store) (`index.js` HTTP + WebSocket, `store.js` Postgres or in-memory). Deploy steps in `server/README.md`.
- `sw.js` — service worker for offline use. Bump `CACHE` when changing cached file names.
- `manifest.webmanifest`, `*.png` — app icons. `apple-touch-icon.png` and `remote-icon.png` must stay square and opaque (iOS rounds them itself); `favicon.png`, `remote-favicon.png`, `icon-*-round.png` are rounded with transparency; `icon-maskable-512.png` is for Android.
- `tests/` — Playwright test suites (see below).

No build step, no framework; the pages depend only on Google Fonts (Golos Text, PT Sans Narrow, PT Serif) and qrcodejs from cdnjs. The server uses `ws` and `pg`.

## How it works

- **State** lives in `localStorage` key `prompter-v1` (settings + `scripts: [{id, text, t}]` + `cur`). Older single `text` is migrated into `scripts`. Remote topic is in `prompter-topic`; remote page keeps its topic in `remote-topic`.
- **Sync of scripts** (single owner): the «Войти» / cloud button in the editor. A device logs in once with the owner password (`OWNER_PASSWORD` on Railway, `POST /api/login`) and gets the key of the owner's space; on first login the space the device already used is adopted as the owner's. `localStorage` stays the source of truth; sync state is in `prompter-sync` (`key, seq, dirty, gone, dev, name`). Edits mark scripts dirty (`touch`), deletions leave a tombstone (`drop`); `sync()` posts dirty ones to `/api/sync` ~1.5 s later and applies what changed since `seq`. Last write wins per script by `t`. The server sends `{t:'changed'}` over WebSocket to the other devices. Offline: edits wait and go out on `online` / reconnect. Logging in merges this device's scripts in and drops its untouched sample. `S.cur` and settings are not synced. «Выйти» stops syncing, scripts stay on the device. `name` (default from the user agent: iPhone / iPad / Mac…) is how the device shows up on the remote.
- **Markup** in script text: `# Section` → heading (jump list via the «Разделы» button), `[note]` → small dim italic, not to be read, skipped by voice following, `*accent*` → bold with yellow underline. Editor toolbar above the text (`#fmt`, `fmt()`): «Раздел» toggles `# ` on the lines of the selection / cursor, «Ремарка» and «Акцент» wrap or unwrap the selection (per line if it spans lines; no selection → empty pair with the cursor inside). Edits go through `execCommand('insertText')` so native undo works; buttons `preventDefault` on pointerdown to keep the selection.
- **Auto scroll**: speed in px/s = `fontPx() * S.speed * 0.12`. Countdown 3-2-1 before start. Tap on text = pause/start; drag = scroll; reaching the end pauses; Start at the end restarts from the top.
- **Voice following**: Web Speech API (`SpeechRecognition`/`webkitSpeechRecognition`, `ru-RU`, continuous + interim). Readable words are wrapped in `span.w`; `follow()` matches the last heard tokens against the next ~30 words (prefix-based fuzzy match for Russian inflections) and scrolls smoothly to the matched word, highlighted with `.cw`. Recognizer is restarted on `onend` while listening.
- **Remote**: WebSocket `/ws` of the Prompter server, room = topic `sfl-…`. Remote page modes: *login* (password), *pick* (list of open prompters of the owner — every Prompter page sends `{t:'watch', key, dev, name}` and joins its room; the remote sends `{t:'list', key}` and gets live `{t:'list', items}`; it goes straight to the last chosen or the only one), *control*, and the old QR / link `remote.html#sfl-…` which works without login. The remote shares `prompter-sync` with Prompter on the same device (same origin): logging in on one logs in the other (`join:1` flag makes Prompter merge its scripts). Remote sends `{t:'cmd',c}` with `toggle play pause faster slower bigger smaller back fwd top status` and gets `{t:'ack',n}` (n = prompters online). Server sends `{t:'peers'}` on every join/leave; prompter publishes status only while a remote is connected (`remoteOn`), on changes and every 5 s while running; server keeps the last status for remotes that join later. Both pages reconnect with backoff and ping every 25 s.
- **Keys**: Space / PageDown / → / Enter = start-pause, PageUp / ← = back 3 lines, ↑/↓ = speed, Home = top, Esc = back to editor. Works with Bluetooth clickers and pedals.
- **Fullscreen** button is hidden where the Fullscreen API is unavailable (iPhone) and in standalone mode.

## Panel layout (reading screen)

Three groups: «Управление» (edit, play, mic, top, remote | speed), «Текст» (size | width | align, font & line-spacing sheet, sections), «Вид» (theme, mirror, fullscreen | reading line ↑↓, guide line, focus highlight).

- ≥1600px: one row, sub-labels («Скорость», «Размер», «Ширина», «Строка») visible.
- 700–1599px: one row if it fits with buttons ≥ 36px (first with the theme name, then without: `#panel.nn`), e.g. iPad 11" landscape 1180–1210px; otherwise (`#panel.two`, e.g. iPad portrait, 1024) grid «Управление | Вид» on top, «Текст» full width below. `fitBar()` picks the mode. No sub-labels.
- <700px (phones): groups stacked, 16px between groups; one line per group.
- All widths: the three groups sit in one card `#panel` (`#f5f5f5`, dark `#1b1b1f`, radius 14, padding 16, 24px between groups side by side, 10px under group titles). Small text button «Скрыть панель ⌄» without background (`#hidebar`, 13px) in the card's top-right corner.
- Button size `--bs` is set by `fitBar()` in JS: starts at 42px and shrinks (min 24px) until no group row overflows. Icon buttons are square; the theme button shows its name only from 1000px.
- Buttons white, border `#ebebeb`, radius 11; steppers (speed, size, width, line: `span.stpr` around − value +) background `#ebebeb` (dark `#2a2a30`), radius 12, panel background is a gradient to the theme color with `backdrop-filter: blur(2px)` and a masked top edge.

Icons: Lucide (lucide.dev, ISC), remote icon `device-remote` from Tabler (MIT), inlined as SVG.

## Tests

```bash
pip install playwright && python -m playwright install chromium
python tests/test_core.py      # 70 checks: reading, controls, remote commands, persistence, layouts
python tests/test_features.py  # 98 checks: markup buttons, scripts, markup, sections, focus, font/spacing, clickers, voice (fake recognizer), status, PWA files, layouts
cd server && npm install && cd .. && python tests/test_sync.py   # 49 checks end to end with the real server: login, live sync, deletion, offline, conflicts, logout, remote list / choice / login, QR link
```

`test_core` / `test_features` replace `WebSocket`, `QRCode` and `SpeechRecognition` with fakes, so they need no network. `test_sync` starts `server/index.js` in memory mode on a free port; with `PROMPTER_TEST_SERVER=https://…` and `PROMPTER_TEST_PASSWORD` it runs against another server — only a test one: it writes test scripts into the owner's space. Python Playwright must match the preinstalled browser (e.g. `pip install playwright==<version of node playwright>`). Run both after every change; also check the panel visually at 393, 820, 1180 and 1512px widths, light and dark themes.

## Next (discussed, not done)

- Countdown length setting, Apple Watch control via Shortcuts, timer with target duration — offered, not requested yet.
