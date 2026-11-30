# WOS Bot

Visual automation for **Whiteout Survival**. The game runs on Windows in the consumer Google Play Games client (window title `Whiteout Survival - <name>`, process `crosvm`, portrait client around 563×1024, Thai UI). That client exposes no ADB, so the bot captures the window with Win32 and clicks inside the client area.

An external agent can drive one session through the JSON API below. YAML tasks and the web UI still work.

Python 3.13 on the PC that runs the game. This repo also imports on other platforms so the coordinate, matching, and API tests can run without the game.

## Quick start

On the Windows PC, from a terminal:

```bat
git clone https://github.com/austxio/WOS-Bot.git
cd WOS-Bot
py -3.13 -m pip install -r requirements.txt
py -3.13 app.py
```

Open **http://127.0.0.1:8000**. `python app.py` binds `127.0.0.1` only. Set `WOS_HOST=0.0.0.0` to listen on every interface, and `WOS_PORT` to change the port.

`screenshots/`, `templates/`, `tasks/`, `static/`, and `data/` are created on startup. A fresh clone no longer crashes because those folders were missing when static files were mounted.

The consumer Google Play Games client has no ADB. Leave the device on **Window**. `Connect GPG` is only for an emulator that actually accepts `adb connect`.

## Session preflight

Capture and input stay off until you start a session. The bot does not open, focus, or click the game on its own.

Confirm all three, then start:

1. Whiteout Survival is open and ready.
2. The intended account, skin, and screen layout are active.
3. Other work is finished and you are explicitly starting this session.

The dashboard has the same checkboxes. Ending the session stops an in-progress task and blocks the API again. A process restart starts closed.

```bat
curl.exe -s -X POST http://127.0.0.1:8000/agent/session/start -H "Content-Type: application/json" -d "{\"game_ready\":true,\"account_ready\":true,\"user_started\":true,\"note\":\"daily\"}"

curl.exe -s http://127.0.0.1:8000/agent/status

curl.exe -s -X POST http://127.0.0.1:8000/agent/session/stop
```

In PowerShell, quote the JSON with single quotes instead of `\"`.

## Agent API

Call these in a loop after the session is open. Pixel coordinates are the game **client area**, which is also the screenshot (origin at the top-left of the client, not the screen, and not the window title bar). `normalized: true` uses 0..1 of that area, so a resize still hits the same relative spot. Every tap re-reads the window position, so a move is picked up.

The window must be visible for capture. The screenshot is a copy of the screen pixels over the client. A window covering the game is what you will get back.

| Method | Path | Body |
|--------|------|------|
| `GET` | `/agent/status` | Session, input mode, DPI awareness, reset day. Does not touch the game until a session is open. |
| `GET` | `/agent/screenshot` | JSON: `width`, `height`, `origin_x`, `origin_y`, `image_base64` |
| `GET` | `/agent/screenshot?format=png` | PNG bytes. Size and origin are `X-Client-Width`, `X-Client-Height`, `X-Client-Origin-X`, `X-Client-Origin-Y` |
| `POST` | `/agent/tap` | `{"x":120,"y":340}` or `{"x":0.5,"y":0.8,"normalized":true}` |
| `POST` | `/agent/swipe` | `{"x1":0.5,"y1":0.8,"x2":0.5,"y2":0.2,"normalized":true,"duration_ms":400}` |
| `POST` | `/agent/back` | no body. Escape on the window, Android BACK over ADB |
| `POST` | `/agent/type` | `{"text":"hello"}` |
| `POST` | `/agent/find` | `{"template":"mail_button.png","confidence":0.8}` |
| `POST` | `/agent/settings` | `{"input_mode":"sendinput"}` |
| `GET` | `/agent/ledger` | Today's records, reset day, next reset |
| `POST` | `/agent/ledger` | Record an outcome. `state` is `claimed`, `skipped`, `unavailable`, `failed`, or `unresolved`. `claimed` must be `verified: true` |
| `POST` | `/agent/ledger/decide` | Whether a target may be acted on today |

```bat
curl.exe -s -o screen.png http://127.0.0.1:8000/agent/screenshot?format=png

curl.exe -s http://127.0.0.1:8000/agent/screenshot

curl.exe -s -X POST http://127.0.0.1:8000/agent/tap -H "Content-Type: application/json" -d "{\"x\":0.5,\"y\":0.85,\"normalized\":true}"

curl.exe -s -X POST http://127.0.0.1:8000/agent/swipe -H "Content-Type: application/json" -d "{\"x1\":0.5,\"y1\":0.8,\"x2\":0.5,\"y2\":0.3,\"normalized\":true,\"duration_ms\":400}"

curl.exe -s -X POST http://127.0.0.1:8000/agent/back

curl.exe -s -X POST http://127.0.0.1:8000/agent/type -H "Content-Type: application/json" -d "{\"text\":\"hello\"}"

curl.exe -s -X POST http://127.0.0.1:8000/agent/find -H "Content-Type: application/json" -d "{\"template\":\"mail_button.png\",\"confidence\":0.8}"
```

`/agent/find` returns `found`, the box, `center_x` / `center_y`, `confidence`, `scale`, and the center as `normalized`. A miss is still `ok: true` with `found: false` and the best score, so the agent can see a near match. A missing file is 404.

Input while a YAML task is running returns 409.

The older GUI routes (`POST /screenshot`, task run/stop, template crop) are unchanged. `POST /screenshot` is also blocked until a session is open.

## Clicks without stealing the desktop

The process calls `SetProcessDpiAwarenessContext` (per-monitor v2) before it reads any window, so client pixels, the screenshot, and the cursor are all physical pixels. It does not multiply by DPI/96 a second time. It also does **not** call `SetForegroundWindow`.

`WOS_INPUT_MODE` (or `POST /agent/settings`):

| Mode | What it does | Foreground | Verified here |
|------|----------------|------------|----------------|
| `sendinput` (default) | Real pointer via SendInput. Cursor position is saved and restored after a short settle (`WOS_CLICK_SETTLE_MS`, default 40). | Required. Refused with "not the active window" if the game is not already in front. | The coordinate math is tested. The click itself needs the Windows PC. |
| `message` | `PostMessage` of mouse move / button down / up to the deepest child under the point. Cursor does not move. | Not required. | Implemented and unit-tested as a message plan. **Not verified against crosvm.** The guest reads the host pointer, so posted messages are expected to be ignored until the real PC shows otherwise. |
| `pyautogui` | Previous click, then the cursor is moved back. Also used automatically if SendInput returns a failure. | Required. Same refusal, no focus steal. | Needs the Windows PC. `pyautogui` is in `requirements.txt`. |

If message mode's `PostMessage` fails, the bot tries `sendinput` and then `pyautogui`. A successful post does not fall through, because a queued message is not proof the game saw it. Switch mode explicitly when testing that.

Keyboard follows the same split. Escape and typing in `sendinput` / `pyautogui` go to the focused window, so the game must already be in front. Message mode posts `WM_KEY*` / `WM_CHAR` and does not check focus. ADB types with `adb shell input text` and cannot send arbitrary Unicode.

## Action ledger

Records live in `data/ledger.jsonl` and survive a restart. The reset day is a calendar date in `WOS_RESET_TZ` (default `UTC`) that rolls at `WOS_RESET_HOUR` (default `0`). Set those to the game server's reset if it is not 00:00 UTC. The ledger page is http://127.0.0.1:8000/ledger .

Before a click, `POST /agent/ledger/decide`:

- `skip` — a **verified claim** already exists for this reset day. Do not click.
- `confirm` — the last attempt is `unresolved`. Click only after the UI still shows the control (`confirm_available: true`).
- `act` — nothing verified blocks a new look. This is not permission to click blind.

A YAML step can opt in without changing old tasks:

```yaml
- action: find_and_tap
  template: claim-all_button.png
  ledger_surface: daily_missions
  ledger_workflow: daily_missions
  ledger_target: claim_all
```

A fresh template match counts as "still on screen", so an unresolved `find_and_tap` may retry. A plain `tap` does not retry an unresolved target, because there is no new visual proof. After the click the engine appends `unresolved`. The agent marks `claimed` with `verified: true` only after it has checked the screen.

```bat
curl.exe -s -X POST http://127.0.0.1:8000/agent/ledger/decide -H "Content-Type: application/json" -d "{\"surface\":\"daily_missions\",\"workflow\":\"daily_missions\",\"target\":\"claim_all\",\"confirm_available\":false}"

curl.exe -s -X POST http://127.0.0.1:8000/agent/ledger -H "Content-Type: application/json" -d "{\"surface\":\"daily_missions\",\"workflow\":\"daily_missions\",\"target\":\"claim_all\",\"action\":\"tap\",\"state\":\"claimed\",\"verified\":true}"

curl.exe -s http://127.0.0.1:8000/agent/ledger
```

The daily-missions workflow, surface inventory, and orchestrator are specified in `docs/plan/autonomous-operator.md` and are not built yet. A native desktop GUI is specified in `docs/plan/native-gui-windows.md` and is not built yet.

## Tasks

| Action | Description |
|--------|-------------|
| `find_and_tap` | Find a template and tap its center. Retries, timeout, and multi-scale matching. |
| `tap` / `swipe` | Client-area pixels |
| `wait` | Interruptible. Stop ends the wait. |
| `tap_back` / `tap_dismiss` | Back / Escape. Does not pull the window forward. |
| `if_found` | THEN / ELSE |
| `loop` / `loop_until_found` / `loop_templates` | Stop is checked during the delay |
| `run_task` | Run another YAML file |
| `verify` | Template must appear before `timeout` seconds |
| `screenshot` | Save under `screenshots/` |
| `repeat` | Repeat the previous steps |

`find_and_tap` tries scale 1.0 first (same speed as before when the window size is unchanged) and otherwise searches about 0.55×–1.5×. The log includes the step number, the best confidence, and the scale.

`POST /tasks/stop` sets one global stop. Waits, retry delays, and loop delays wake up within about 50 ms. A stopped task is not reported as completed.

Templates are checked before a task is allowed to send input. `tasks/daily_rewards.yaml` still has placeholder steps with an empty `template:`, so validation refuses to start that file until those steps have images or are removed. `tasks/mail_reward.yaml` points at templates that exist.

Useful step fields: `confidence` (default 0.8), `retries` (3), `retry_delay` (1), `timeout` (10, also the cap on find retries; `0` means no time cap), `optional`, `ignore_badge`.

## GUI routes

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Dashboard, including the session gate |
| `POST` | `/session/start` and `/session/stop` | The dashboard form |
| `GET` | `/ledger` | Reset-day history |
| `GET` | `/devices` | List devices |
| `POST` | `/device` | Select a device |
| `POST` | `/tasks/{file}/run` | Run a task. 403 if no session, 400 if a template is missing |
| `POST` | `/tasks/stop` | Stop the running task |
| `POST` | `/screenshot` | GUI screenshot, base64, session required |
| `WS` | `/ws/logs` | Live log |

## Layout

```
app.py            server, GUI routes, startup directories
agent_api.py      /agent JSON API
device.py         window + ADB, DPI awareness, session on each device
wininput.py       message / sendinput / pyautogui delivery
coords.py         client, normalized, and screen mapping
session.py        preflight gate
ledger.py         reset-day JSONL ledger
engine.py         YAML tasks, stop, retries, validation
vision.py         multi-scale template match
settings.py       WOS_* environment settings
tasks/  templates/  screenshots/  data/  views/
docs/plan/autonomous-operator.md
docs/plan/native-gui-windows.md
```

## Tests

```bat
py -3.13 -m pytest
```

Covered without the game: coordinate mapping (move, resize, DPI, virtual desktop), template match on synthetic images and `templates/mail_button.png`, multi-scale, the session gate, the ledger reset boundary, task stop during a wait, and the agent API against a fake device.

Not covered here, and needs the Windows PC with the game open:

- BitBlt of the real crosvm window, including when it is covered or minimized
- Whether `sendinput` clicks land in the Thai client, and whether 40 ms is enough settle before the cursor is restored
- Whether `message` mode does anything at all inside Google Play Games
- DPI on a non-100% display and a window dragged between monitors
- The real reset hour of the account's server

## Environment

| Variable | Default | Meaning |
|----------|---------|---------|
| `WOS_INPUT_MODE` | `sendinput` | `message`, `sendinput`, or `pyautogui` |
| `WOS_CLICK_SETTLE_MS` | `40` | Pause after a SendInput click before the cursor returns |
| `WOS_WINDOW_TITLE` | `Whiteout Survival` | Substring of the game window title |
| `WOS_RESET_TZ` | `UTC` | Time zone of the ledger reset day. `UTC` still works if Windows has no zone database. |
| `WOS_RESET_HOUR` | `0` | Hour the reset day rolls, in that zone |
| `WOS_HOST` | `127.0.0.1` | Address used by `python app.py` |
| `WOS_PORT` | `8000` | Port used by `python app.py` |

## License

MIT

Made by [Augustinus](https://github.com/austxio)
