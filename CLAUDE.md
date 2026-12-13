# Prompter

Web teleprompter for reading a script from a second phone placed next to the camera, plus a phone remote.
Live at https://alekseikirov.github.io/prompter/ (GitHub Pages, branch `main`, root). Pushing to `main` deploys in 1–2 minutes.

UI language is Russian. The owner is a product/UX designer: match visual details precisely (spacing, sizes in px) and keep the Figma-based look.

## Files

- `index.html` — the whole prompter app (editor + reading screen + dialogs), one self-contained file: CSS + HTML + one inline script.
- `remote.html` — the phone remote. Opened via QR code / link `remote.html#<topic>`.
- `sw.js` — service worker for offline use. Bump `CACHE` when changing cached file names.
- `manifest.webmanifest`, `*.png` — app icons. `apple-touch-icon.png` and `remote-icon.png` must stay square and opaque (iOS rounds them itself); `favicon.png`, `remote-favicon.png`, `icon-*-round.png` are rounded with transparency; `icon-maskable-512.png` is for Android.
- `tests/` — Playwright test suites (see below).

No build step, no framework, no dependencies besides Google Fonts (Golos Text, PT Sans Narrow, PT Serif) and qrcodejs from cdnjs.

## How it works

- **State** lives in `localStorage` key `prompter-v1` (settings + `scripts: [{id, text, t}]` + `cur`). Older single `text` is migrated into `scripts`. Remote topic is in `prompter-topic`; remote page keeps its topic in `remote-topic`.
- **Scripts are per device** — there is no sync yet (see "Next").
- **Markup** in script text: `# Section` → heading (jump list via the «Разделы» button), `[note]` → small dim italic, not to be read, skipped by voice following, `*accent*` → bold with yellow underline.
- **Auto scroll**: speed in px/s = `fontPx() * S.speed * 0.12`. Countdown 3-2-1 before start. Tap on text = pause/start; drag = scroll; reaching the end pauses; Start at the end restarts from the top.
- **Voice following**: Web Speech API (`SpeechRecognition`/`webkitSpeechRecognition`, `ru-RU`, continuous + interim). Readable words are wrapped in `span.w`; `follow()` matches the last heard tokens against the next ~30 words (prefix-based fuzzy match for Russian inflections) and scrolls smoothly to the matched word, highlighted with `.cw`. Recognizer is restarted on `onend` while listening.
- **Remote**: via public ntfy.sh. Prompter subscribes (SSE) to `https://ntfy.sh/<topic>`; remote POSTs commands: `toggle play pause faster slower bigger smaller back fwd top status`. Prompter publishes its status JSON to `<topic>-s` only after a remote has appeared (`remoteOn`), on changes and every 15 s while running; the remote polls `<topic>-s/json?poll=1&since=10m` on open, then listens via SSE. Free ntfy.sh has daily message limits.
- **Keys**: Space / PageDown / → / Enter = start-pause, PageUp / ← = back 3 lines, ↑/↓ = speed, Home = top, Esc = back to editor. Works with Bluetooth clickers and pedals.
- **Fullscreen** button is hidden where the Fullscreen API is unavailable (iPhone) and in standalone mode.

## Panel layout (reading screen)

Three groups: «Управление» (edit, play, mic, top, remote | speed; small hide-panel chevron in the group title), «Текст» (size | width | align, font & line-spacing sheet, sections), «Вид» (theme, mirror, fullscreen | reading line ↑↓, guide line, focus highlight).

- ≥1600px: one row, sub-labels («Скорость», «Размер», «Ширина», «Строка») visible.
- 1360–1599px: one row, no sub-labels.
- 700–1359px (tablets): grid «Управление | Вид» on top, «Текст» full width below; one line per group, no sub-labels.
- <700px (phones): one card `#f1f1f1`, radius 14, padding 16, 16px between groups, 10px under group titles; one line per group.
- Button size `--bs` is set by `fitBar()` in JS: starts at 42px and shrinks (min 24px) until no group row overflows. Icon buttons are square; the theme button shows its name only from 1000px.
- Group background `#f1f1f1` (dark themes `#1b1b1f`), panel background is a gradient to the theme color with `backdrop-filter: blur(2px)` and a masked top edge.

Icons: Lucide (lucide.dev, ISC), remote icon `device-remote` from Tabler (MIT), inlined as SVG.

## Tests

```bash
pip install playwright && python -m playwright install chromium
python tests/test_core.py      # 70 checks: reading, controls, remote commands, persistence, layouts
python tests/test_features.py  # 74 checks: scripts, markup, sections, focus, font/spacing, clickers, voice (fake recognizer), status, PWA files, layouts
```

Tests run against the local files and replace `EventSource`, `fetch`, `QRCode` and `SpeechRecognition` with fakes, so they need no network. Run both after every change; also check the panel visually at 393, 820, 1180 and 1512px widths, light and dark themes.

## Next (discussed, not done)

- **Sync scripts between devices.** Plan: small backend on Railway (owner already uses it) with a database; devices pair once by a sync code / QR (like the remote), no login; offline-first — keep `localStorage` as the source of truth and push/pull changes when online, last-write-wins per script by `t`. Could also replace ntfy.sh for the remote (WebSocket on the same server) to avoid ntfy limits.
- Countdown length setting, Apple Watch control via Shortcuts, timer with target duration — offered, not requested yet.
