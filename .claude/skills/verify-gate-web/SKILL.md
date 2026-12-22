---
name: verify-gate-web
description: Drive the rail crossing gate fault web app (tools/server.py + prototype/index.html) on a disposable instance, the way a khaeng user does, and capture proof. Use before claiming a change to the server, the API, or a web page works; for "verify", "prove it", "repro in the app", or checking a page by account role (khaeng, hq, superuser).
---

# Verify the gate fault web app

The app is one Python stdlib server (`tools/server.py`) that serves the SPA `prototype/index.html` and the JSON API `/api/*` over SQLite. Users sign in with a khaeng account for their own khaeng, `hq` for read-only access, or `superuser` for admin access, and work through numbered tabs.

**Never drive the live service.** The live site runs on port `8000` with data in `C:\gate-data`, behind a Cloudflare tunnel. It holds real LINE data. The helper refuses port 8000 and that folder. Do not open `http://127.0.0.1:8000` or `localhost:8000` to verify anything, do not run `gate_supervisor.py` or `server.py --reset`, and do not copy files out of `C:\gate-data`.

Helper (run from the repo root, any shell):

```
python .claude/skills/verify-gate-web/scripts/verify_gate.py <launch|doctor|api|db|creds|stop> ...
```

Every run lives in `%TEMP%\gate-verify\<run_id>\`: `data\` (scratch DB, removed by `stop`), `evidence\` (kept), `server.log`, `state.json`. Commands default to the newest run; pass `--run <dir>` to pick one.

- **Antigravity on Windows:** Run `verify_gate.py` with `BypassSandbox: true`, because the repo is on `G:\` and a server started inside the terminal sandbox cannot be reached by subsequent commands or the `browser` subagent. For `launch`, pass `--wait` and set `IsDaemon: true` with `WaitMsBeforeAsync: 10000` so the command stays alive until `verify_gate.py stop` terminates the server PID (otherwise Windows Job Object cleanup terminates the detached server when `launch` exits).

## Launch

```
python .claude/skills/verify-gate-web/scripts/verify_gate.py launch --four-khaengs
```

- Seeds a fresh DB from the repo seed (Khon Kaen has 180 gates in the [source registry](../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx)). With `--four-khaengs`, it also imports draft registries for ลำชี (124, [source](../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ลช.xlsx)), นครสวรรค์ (96, [source](../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.นว.xlsx)), ลำปาง (110, [source](../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ลป.xlsx)), and แก่งคอย (57, [source](<../../../data/source/ข้อมูลเครื่องกั้นถนน ในเขตพื้นที่รับผิดช.pdf>)); together these source-backed registries contain 567 active gates. Leave the flag off when only Khon Kaen matters.
- Sets one random test password for each default account, stored only in `<run>\credentials.json`. `creds` prints that path. Read it to type into the login form. Never paste it into chat, a commit, or an issue.
- Starts the server on the first free port from `8020`, with empty `LINE_CHANNEL_SECRET` and `GATE_INTERNAL_SECRET`, so no LINE or n8n call can authenticate to it.
- Ready means `/api/health` answers, a login succeeds, and `/api/bootstrap` returns 200. It prints `[READY] http://127.0.0.1:<port>` and the health counts. The seed includes synthetic open faults; treat them as test fixtures, not source data.
- Wait for the readiness output. Code changes need `stop` then `launch`: the server does not reload.

## Doctor

```
python .claude/skills/verify-gate-web/scripts/verify_gate.py doctor
```

Read-only. Checks the PID is alive, the port belongs to that PID, `server.log` names this run's DB, health and `/api/auth/me` answer, and the git revision has not changed since launch. Run it first whenever anything looks off. `[WARN] โค้ดเปลี่ยนหลัง launch` means relaunch before you prove anything.

## Drive

**UI: the built-in browser pane** (`mcp__Claude_Browser__*`) on the run's URL. Read the page with `find` and `read_page`. Act with `form_input` and `computer left_click` by `ref`. Handles, in order of preference:

- Accessible names: buttons and labels are Thai text, for example button `เข้าสู่ระบบ`, textbox `รหัสผ่าน *`, nav buttons `4. แจ้งเหตุขัดข้อง`, `5. งานค้าง`.
- Element ids: `#inpRepSearch`, `#selRepGate`, `#btnSaveNewIncident`, `#btnSaveProgress`, `#btnCloseJob`, `#inpGateSearch`, `#selGateKm`, `#lineTextarea`, `#btnParseLine`. The feature files list them per page.
- `#mainNav [data-page=main|khaeng|gate|report|close|arch|flow]` for tabs.

The SPA re-renders the page after almost every input. **Every `ref` goes stale after a click or fill.** Run `find` again before the next action. Batch only actions that do not depend on a fresh ref.

**UI in Antigravity:** Delegate UI actions to the `browser` subagent (`invoke_subagent`, `TypeName: "browser"`, `Model: "flash"`) on the run URL (never port 8000). Pass the test password from `credentials.json` only inside the subagent brief—never print it in chat, commits, or files.

**API and data: the helper.**

```
python .claude/skills/verify-gate-web/scripts/verify_gate.py api GET api/faults --as hq --save faults-hq
python .claude/skills/verify-gate-web/scripts/verify_gate.py api POST api/faults --as khonkaen --json-file body.json --expect 200
python .claude/skills/verify-gate-web/scripts/verify_gate.py db "SELECT id, gate_id, report_telegram FROM fault" --save faults-db
```

- `api` logs in as `--as <username>` (cookie session) or anonymous without it. Write paths **without a leading slash** (`api/faults`). Git Bash rewrites `/api/...` to a Windows path, and the helper refuses that.
- `db` opens the SQLite file read-only. Use it for side effects. Never write to the DB directly to make a journey pass.
- Accounts: `khonkaen lamchi nakhonsawan lampang kaengkhoi` (role khaeng, edit own khaeng only), `hq` (view only), `superuser` (admin, edit any khaeng).

## Evidence

Save to the run's `evidence\` folder, named by feature and step:

- `api ... --save <name>` and `db ... --save <name>` write `<name>.json`.
- Browser screenshots are saved by the pane under the session's `tool-results\`. Copy the one you cite into `evidence\` with `cp`. In Antigravity, copy the screenshot path from `BROWSER_HOST_FACTS` into `<run>\evidence\`.
- Proof standard: drive the real user path in the browser, not the API, when the claim is about the UI. Capture the action and the result (the success banner), then a **second view** of the stored state: a `db` row and an `api` read as another account (for example `hq`). Record before-and-after counts for any mutation. A banner alone does not prove the save.
- Use the API directly only when the claim is about the API, or to set up a precondition. Say which you did.

## Cleanup

```
python .claude/skills/verify-gate-web/scripts/verify_gate.py stop
```

Kills only this run's PID (with its child tree), deletes `data\` and `credentials.json`, and keeps `evidence\`, `server.log`, `state.json`. It prints the kept evidence path. Run it after every attempt, failed ones included. To find runs you left behind: `dir %TEMP%\gate-verify`. Then `stop --run <dir>` each one whose `state.json` has no `stopped_at`. Never kill `python.exe` by name: the live server is a python process too.

## Feature map

`features/README.md` indexes the journeys. Read the matching file before driving a feature, and keep it true when the app changes (`/pstack:maintain-verification-skill`).
