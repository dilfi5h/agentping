# AgentPing Design Document

> AgentPing: general task-status push for coding agents. Any agent running a task on any
> server sends status cards to your phone in real time, with look-back history.
> Read-only, battery-friendly, zero-intrusion.
> Parallel to and independent of PiPilot (PiPilot = control, AgentPing = notification); no shared code.

Status: design finalized 2026-09-12. Progress: M1 server ✅ (§5), M3 App MVP ✅ (v0.0.1 released,
repo github.com/dilfi5h/agentping, verification via tag→CI→deb fetch), M2 in progress (agent-notify ✅ +
pi/opencode hooks ✅, claude not wired).
Additional decisions (2026-09-12 kickoff): ① topic discovery = reporter double-writes to the catch-all topic (§3.3/§3.4); ② waiting is a read-only snapshot with no resolution event; ③ `started` is never published, but the reporter records a local timestamp so hook-path finished/failed/waiting can fill `dur`; ④ timeline sorting always uses the ntfy frame's `time`; `ts` is display-only. Session-timeline **Gap** is this turn's `dur` (work), not the wall-clock delta between cards; a long pause is labeled **later**.

## 1. Goals and Non-Goals

**Goals (V1)**

- One-way read-only push: four states of an agent task (started / finished / failed / waiting)
- Battery first: steady-state power target < 1%/day (no polling, no wake-lock abuse, one long connection for all subscriptions)
- Performance first: end-to-end message latency < 2s (< 1s on a LAN-quality server); history queries hit local Room, in milliseconds
- Coverage: agents with hooks get native integrations (pi / Claude Code / Codex / OpenCode / Gemini CLI); the rest fall back to process wrapping (100% coverage)
- Human-readable at a glance: messages are readable without the App (official ntfy App / SMS-style fallback)

**Non-Goals (explicitly not in V1)**

- ❌ Any write operation: no approving, no aborting, no replying. The App holds no publish token; the server denies writes at the permission layer
- ❌ Two-way channels, remote terminal, file transfer
- ❌ Desktop client, multi-user, web UI
- ❌ tmux screen-scraping state detection (revisit in V2; heuristics are fragile)

## 2. Overall Architecture

```
┌─ server (deb etc.) ────────────────────────┐      ┌─ phone ──────────────┐
│ agent(hook) ─▶ agent-notify ──HTTPS POST──┼─▶ ntfy ─WebSocket─▶ AgentPing │
│            (bash wrapper + body.py: JSON)   │    (systemd,    foreground    │
│ agentping run <cmd> (process-wrap fallback) │    read-only token) service+Room │
└────────────────────────────────────────────┘      └────────────────────────┘
```

Component responsibilities:

- **agent-notify** (server: bash wrapper + `agentping-ntfy-body.py`): the only server-side
  program. The wrapper resolves state/config and tags; the Python helper assembles the JSON,
  applies debounce and `dur`, and POSTs to ntfy with a token (2s timeout). Any internal error →
  one stderr line + exit 0 (never affects the agent itself)
- **ntfy** (server, official single binary + systemd): the message bus. Ships auth, offline
  cache, topic permissions, keepalive. Zero custom code
- **AgentPing App** (Android): a foreground service holding one WebSocket subscription for all
  topics; Room local history; system notifications; card timeline UI

## 3. Protocol Specification (v1, detailed)

### 3.1 Transport Carrier and Dual-Format Design

The push carrier is ntfy's message field. **One message, two readings** (the key design):

- `title` = human-readable summary, template `[<{host}>] {agent} {state label}`, e.g. `[deb] pi Awaiting approval`
- `message` = **single-line JSON** (§3.2 structured payload)

Effects:
- AgentPing parses the message's JSON → structured card; on parse failure (invalid JSON) → the whole message renders as plain text, never crashes
- Subscribing to the same topic with the official ntfy App still reads title + message fine (the message is a JSON string, acceptable readability) — that's the debugging and fallback channel

### 3.2 Payload Schema (AgentPing v1)

```json
{
  "v": 1,
  "agent": "pi",
  "host": "deb",
  "state": "waiting",
  "task": "fix login bug",
  "detail": "permission.ask: Bash(rm -rf /tmp/x)",
  "session": "sess_fe97e70b",
  "ts": 1760000000000,
  "dur": 123000
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `v` | int | ✅ | Protocol version, always 1. On v>1 the App renders with capability degradation (unknown fields are ignored) |
| `agent` | string | ✅ | Lowercase identifier: `pi` `claude` `codex` `gemini` `opencode` `shell` (L2 wrapper default) or any custom string. The App renders unknown agents with a generic style |
| `host` | string | ✅ | Machine name; the reporter takes `hostname -s` automatically, overridable via `--host` |
| `state` | string | ✅ | One of four, lowercase: `started` / `finished` / `failed` / `waiting`. waiting is a read-only snapshot with no resolution event (after approving locally the task keeps running; the waiting entry isn't retracted and later finished/failed naturally supersede it in the timeline). **`started` remains a legal state (hooks may keep sending it), but the reporter doesn't publish it** (high frequency, no action value; if the App ever receives one it only enters the timeline without a notification) |
| `task` | string | ❌ | One-line task summary, ≤80 chars recommended. Source: prompt snippets / file names available in the hook context; omit if unavailable |
| `detail` | string | ❌ | Extra info ≤500 chars: exit code, error message, the exact command of a permission request |
| `session` | string | ❌ | Session identifier (passed through verbatim; the App V1 only displays it). The addressing key for V2 remote operations |
| `ts` | long | ❌ | Millisecond timestamp on the reporter's clock, **display only**. Defaults to ntfy's store time. Multi-server clock drift is untrusted; timeline sorting always uses the ntfy frame's own `time` |
| `dur` | long | ❌ | Task duration in ms, meaningful for finished/failed/waiting. The `agentping run` wrapper passes `--dur`. On the hook path the reporter records a local timestamp on `started` (still not published) and fills `dur` on the later event. The App uses `dur` as the session-timeline **Gap** (this turn's work, including the first card); a long calendar pause between cards is labeled **later**, not Gap. Session cards hide the on-card Duration line so it does not duplicate Gap |

**Validation rules** (lenient on the App side, strict on the reporter side):

- reporter: illegal state/agent values refuse to send (local stderr error); JSON on a single line, no newlines
- App: any missing field / type mismatch → that field takes its default and the message still displays (title + raw text); degrade to plain text only when schema validation fails outright
- Versioning: adding fields = still v1 (backward compatible); changing semantics = v2, the App branches on `v`

### 3.3 ntfy Publish Request (reporter → ntfy)

One publishing style: **ntfy's JSON publish body, POSTed to the base URL**. `topic` / `title` /
`tags` / `priority` live in the body, and the payload JSON (§3.2) is carried as the `message`
string — so the payload is escaped one extra level.

```bash
# Two POSTs, both to the base URL (not /<topic>): ntfy's JSON publish takes "topic" in the body.
# Publishing doesn't support comma-separated multi-topic (only subscribing does), so it's two requests.
curl -m 2 -s -o /dev/null \
  -H "Authorization: Bearer tk_publish_xxx" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d '{"topic":"agentping-deb","title":"[deb] pi Awaiting approval","message":"{\"v\":1,\"agent\":\"pi\",\"host\":\"deb\",\"state\":\"waiting\",\"task\":\"fix login bug\",\"detail\":\"permission.ask: Bash(rm -rf /tmp/x)\",\"session\":\"sess_fe97e70b\",\"dur\":123000}","tags":["robot","hourglass_flowing_sand"],"priority":4,"markdown":false}' \
  https://ntfy.871116.xyz/
# second POST: identical body, "topic":"agentping-all"
```

- **Double-write to the catch-all topic (the topic-discovery mechanism)**: the reporter POSTs once each to `agentping-<host>` and `agentping-all` (two parallel requests, `ThreadPoolExecutor(2)` in `_publish_fields`). The AgentPing App subscribes only to `agentping-all`, so adding a new server needs zero App configuration; `agentping-<host>` stays available for the official ntfy App to subscribe per machine / debug
- **Why the body instead of headers**: `topic` has to travel in the body anyway (the base URL carries none), so header publishing would split one message across path + headers + body. Keeping a single JSON object gives both POSTs one code path (`_publish_fields`) and passes the (possibly CJK) `task` / `detail` through as UTF-8 without any header encoding. `markdown:false` stops ntfy from rendering the message. Sending `Title` / `Tags` / `Priority` as headers and POSTing to `/agentping-<host>` is equally valid ntfy, but it is **not** what ships — `server/agentping-ntfy-body.py` is the single source of truth
- **`message`** = single-line payload JSON (§3.2), exactly one escape level in the request body. The App parses it; the official ntfy App / SMS fallback just shows the raw JSON text
- **Timestamp**: the reporter does **not** send `ts` (it is display-only and untrusted anyway); the App always sorts by the ntfy frame's `time`
- **Priority mapping**: started=**don't push** (the reporter exits 0 directly on `started`) / finished=default(3) / failed=high(4) / waiting=high(4). urgent(5) is reserved for V2 manual testing
- **tags (ntfy emoji)**: `robot` always; per state: finished=`white_check_mark`, failed=`x`, waiting=`hourglass_flowing_sand` (started isn't published, no tag)
- **2s timeout** (`PUBLISH_TIMEOUT_SEC` in the helper; the old 5s curl contract is gone), silent failure — a hook must never stall the agent

### 3.3.1 Second Sink: Feishu Group Bot (shipped 2026-12-08)

Why: the App's delivery depends on a self-maintained WebSocket in a foreground service, which
OriginOS/vivo kills at will (dataSync FGS timeout + ROM background management). A Feishu group
custom bot hands the last mile to the Feishu client, whose offline messages ride the vendor push
channels — so the phone needs **no** AgentPing app, no ntfy, and no background service.

- **Independent sink, not a transport replacement.** `_publish_fields` writes `ntfy` and/or `feishu`;
  `_sink_plan()` resolves which from config. `AGENTPING_SINKS` pins it (`ntfy` / `feishu` / `ntfy,feishu`);
  with no explicit value every *configured* sink is used, so existing ntfy-only installs are unchanged
- **Config**: `AGENTPING_FEISHU_WEBHOOK` (+ `AGENTPING_FEISHU_SECRET` when signature verification is on).
  A custom bot is webhook-only: no App ID/Secret, no `tenant_access_token`, no tenant approval —
  and therefore none of the `21001 Access denied due to platform policy` that personal/豆包 tenants
  hit when they try to call the OpenAPI
- **Payload**: a schema-2.0 message card, built by `_feishu_card(fields)` from the same §3.2 payload.
  `state` → header colour `finished`=green / `waiting`=orange / `failed`=red / `started`=grey; body is
  host/agent/session meta, `task` (bold), `detail` (clipped to 600), `dur` formatted
- **Signature**: `sign = Base64(HMAC-SHA256(key = "<ts>\n<secret>", msg = ""))`, `timestamp` in seconds
  and within one hour. Feishu answers HTTP 200 for business errors, so `_post_feishu` checks `code == 0`
- **Failure isolation**: a failed sink logs one stderr line and returns; the other sink and the agent's
  exit code are never affected. `PUBLISH_TIMEOUT_SEC` semantics unchanged (3s for Feishu)
- **TLS**: `open.feishu.cn` sends its self-signed root in the chain, which OpenSSL 3.x rejects
  (`SELF_SIGNED_CERT_IN_CHAIN`). The helper's existing `_build_tls_context()` CA fallback covers it;
  curl/SecureTransport tolerates it, plain `urllib` without a CA bundle does not

### 3.4 App Subscription Protocol (ntfy JSON stream)

- Connect: `WSS ntfy.871116.xyz/agentping-all/ws?since=<last_id>` (**the App subscribes only to the catch-all topic `agentping-all`**, see §3.3 double-write)
  - Auth via the okhttp request header `Authorization: Bearer tk_read_xxx` (no query parameter needed)
  - `since` = locally persisted id of the last **processed** ntfy message (a Settings prefs cursor, decoupled from the timeline's `time`) → zero loss on reconnect, no duplicates and no gaps
- Stream format: newline-delimited JSON, three frame types:
  - `{"event":"open",...}` connection ready → reset the backoff timer
  - `{"event":"keepalive",...}` server heartbeat ~30s → ignore (okhttp's own ping covers NAT)
  - `{"event":"message","id":"...","time":...,"title":...,"message":...}` → process
- Processing pipeline: dedupe by id (ntfy's idempotent key) → parse the message field as JSON → store in Room (IO thread) → StateFlow updates the UI + system notification

### 3.5 Reporter (agent-notify) CLI Specification

```
agent-notify <state> [options]
  --agent <name>    defaults to shell
  --host <name>     defaults to hostname -s
  --task <text>     summary
  --detail <text>   extra info
  --session <id>
  --dur <ms>
Config sources (priority): env vars AGENTPING_URL / AGENTPING_TOKEN / AGENTPING_DEBOUNCE_SEC
  > /etc/agentping.conf (KEY=VALUE) > ~/.agentping.conf
Behavior contract: any internal error → one stderr line + exit 0; never blocks, never changes the agent's exit code
started: a legal state, hooks may keep calling; the reporter never POSTs it. It records a local timestamp (`${XDG_CACHE_HOME:-~/.cache}/agentping/started/<keyhash>`) so a later finished/failed/waiting can fill `dur` when `--dur` is omitted. Same key as debounce. Marks older than 24h are ignored.
```

**Session debounce** (anti-flood, reporter-side choke point — ntfy has no per-session merge):

- Window: `AGENTPING_DEBOUNCE_SEC` seconds from the **first** event of a key (default **180**; `0` disables → every event publishes immediately, same as pre-debounce).
- Key: `host + "\\0" + session` when `--session` is set; otherwise `host + "\\0" + agent`.
- Applies to **`finished` / `waiting` only**. Window end publishes **one** notice: agent / host / state / session / title / tags / priority / task from the **first** event; subsequent events append their task/detail **text** into `detail` (newline-joined, clipped to 500, earliest kept).
- **`failed` always publishes immediately** and **clears** any pending debounce for that key (so a later flush cannot emit a stale finished/waiting).
- Pending state: `${XDG_CACHE_HOME:-~/.cache}/agentping/debounce/<keyhash>/` (`meta.json` + `parts.jsonl`). A detached sleeper process flushes; the hook itself never waits on the window.
- Linux / macOS / Windows share `agentping-ntfy-body.py` for publish + debounce + started-timestamp `dur` (bash wrappers only assemble env). The wrappers no longer swallow `started` before calling the helper.
- **TLS verification**: publish uses the interpreter's default CA store. If that store is empty (a Homebrew python whose `openssl@N` formula shipped no `cert.pem`, so `default_verify_paths()` points at a missing file — the "never blocks" contract then hides every publish failure), the helper loads the first usable bundle from `SSL_CERT_FILE`, the common distro/macOS paths, or `certifi`. Installed 2026-11-21 after `python@3.15` broke every notification on the macOS dev box.

### 3.6 Per-Agent Hook Wiring (M2 scope: pi + opencode + Claude Code)

| Agent | Trigger | Event → state mapping |
|---|---|---|
| **pi** | extension `~/.pi/agent/extensions/agentping.js` (✅ shipped and device-verified 2026-09-12; API: `before_agent_start`/`agent_end`/`agent_settled`, calls agent-notify via `pi.exec`; on Windows `pi.exec` runs Git Bash with the script path because Node cannot spawn bash scripts directly) | `before_agent_start`→started (task=prompt snippet; the reporter may not publish it), caches this round's task; `agent_end`(stopReason=error)→failed (task+detail=error text); `agent_settled`→finished (task=this round's prompt; skipped if this run already pushed failed). **finished/failed must carry task**, otherwise once started is swallowed the notification body is just the session id |
| **Claude Code** | hooks in `~/.claude/settings.json` | `UserPromptSubmit`→started, `Stop`→finished, `Notification`→waiting (CC routes permission reminders through this event) |
| **opencode** | plugin `~/.config/opencode/plugins/agentping.js` (✅ V1 shipped 2026-09-16; ✅ V2 port 2026-09-19, device-verified end-to-end on OpenCode 2.0.10 — plain `export default { id, setup(ctx) }`; the loader requires a default export `{ id, effect \| setup }` and rejects anything else with `Plugin must export a default definition with an id and an effect or setup function.`; the bare specifier `@opencode/plugin` does not resolve; `setup()` may return a disposer (used to abort the event subscription); spawns agent-notify; on Windows spawns Git Bash with the script path for the same reason; ✅ 2.0.11 TUI: per-turn mapping switched to `session.step.*` because the interactive runner keeps one execution alive across turns) | V2 (verified live on 2.0.10 + 2.0.11 TUI): `permission.hook("evaluate")` when `effect==="ask"` (payload `{sessionID,agent,action,resources,metadata}`)→waiting (action+resources/metadata); `ctx.event.subscribe({signal})` stream with `.data` payloads: `session.inbox.enqueued` (`data.item.payload.text`)→cache task; `session.step.started` (and `session.execution.started` as fallback)→started (may be swallowed); `session.step.ended` `finish=stop\|length\|unknown`→finished; `session.step.ended` `finish=error\|content-filter` or `session.step.failed`→failed; `session.execution.succeeded/failed/interrupted` kept as fallback for one-shot `opencode run`. **V1's `session.idle` / `session.status` / `session.error` events and the `session.hook("prompt")` hook do not exist in 2.x** — the prompt hook registers but never fires; legacy names are kept only as a fallback. Caveat: the plugin is global, so every running opencode process publishes for the same events — extra sessions cause duplicate notifications (some without task). Same-process multi-location fan-out is filtered by `event.location.directory` plus a short in-process debounce. **Subagent sessions (`session.parentID`) are not notified** — the user cannot intervene there |
| **Codex** | `notify` in `~/.codex/config.toml` | agent-start/agent-end JSON args → started/finished |
| **OpenCode / Gemini CLI** | plugin / hooks (check current-version docs at kickoff) | Same-shape mapping |
| **Everything else** (L2 fallback) | `agentping run -- <cmd>` | launch→started; exit 0→finished(dur), non-zero→failed(dur, detail=stderr tail) |

## 4. App Architecture (concrete decisions for battery and performance)

| Decision | Choice | Rationale |
|---|---|---|
| Connection | Foreground service + **single WebSocket** | One connection subscribes to `agentping-all` (catch-all topic, §3.3); ntfy keepalive holds NAT open; zero HTTP polling. Android 14+ requires declaring FGS type `dataSync` and stating the purpose in the settings page |
| Message-loss protection | Resume via `since=<last_id>` | No loss, no duplicates on disconnect; last_id is the ntfy cursor stored in Settings prefs (decoupled from the timeline's `time`); if no cursor exists from before an upgrade, fall back to the newest Room id |
| Reconnect policy | Exponential backoff 1s→2s→…→60s cap; reset on the `open` frame; network-availability callback triggers immediate retry | Balance of battery vs responsiveness |
| Doze/background | Persistent foreground-service notification (silent, min-importance channel, dismissible) | FGS legally sidesteps Android's background-network limits; no wake-locks |
| Start on boot | `BOOT_COMPLETED` receiver restarts the service; can be turned off in settings | The phone resumes subscribing automatically after a server reboot |
| Notification tiers | 3 channels: task status (default, silent) / failure & waiting (sound + banner) / service running (min importance) | Interruption control for a read-only scenario |
| Data flow | WS thread → kotlinx-serialization streaming parse → Room (IO) → StateFlow → Compose | Unidirectional data flow; parse on the stream, never buffer whole |
| UI | Single Activity + Compose: timeline (session cards, search, host/agent chips, Active/Today/Earlier) / settings | Zero custom Views |
| Dependencies | okhttp, room, kotlinx-serialization, compose — no third-party push libs or heavyweight libraries | PiPilot lesson: dependencies must survive the proxy |

**Steady-state power estimate**: 1 WS + 30s heartbeats ≈ a few KB/hour; no GPS / no wakeups / no polling → expected < 1%/day.

## 5. Server-Side Deployment (deb) — ✅ shipped 2026-09-12 (minimal integration config)

Actual deployment (deviations from the original plan verified):

- ntfy v2.28.0 official single binary → `/usr/local/bin/ntfy`, config `/etc/ntfy/server.yml`, systemd `ntfy.service` (dedicated `ntfy` user), listening on `127.0.0.1:2586`
- nginx is a **source-compiled build**: `/usr/local/nginx/`, vhost dir `/usr/local/nginx/conf/vhost/` (`ntfy.871116.xyz.conf` added, with WS upgrade headers; admin paths `/-/` and `/v1/` restricted to 127.0.0.1)
- Cert: deb already has a wildcard cert `*.871116.xyz` (`/root/sh/cert.pem`, expires 2026-11-28); the ntfy subdomain reuses it, no certbot needed
- Auth: `auth-default-access: deny-all`; users/ACL/tokens:
  - `agentping-pub` / `tk_publish_*`: write to `agentping-*` only (token in deb's `/etc/agentping.conf`, used directly by M2 hooks)
  - `agentping-sub` / `tk_read_*`: read `agentping-*` only (for the App). **The App can never hold a write token — the "read-only" promise is enforced at the server layer**
- Cache: `cache-duration: 12h`; `keepalive-interval: 30s`
- ⚠ ntfy publishing doesn't support comma-separated multi-topic (only subscribing does); the double-write must be two POSTs, see §3.3
- Backup requirement: stateless and rebuildable; tracking the config files in dotfiles suffices

## 6. Security

- TLS end to end; least-privilege tokens (read/write separated, §5)
- The detail field may contain command snippets — truncated to 500 chars on the reporter side; the App renders it as plain text (no Markdown/HTML injection surface)
- The ntfy panel/accounts aren't exposed publicly (only ws/publish paths are opened); the admin API is localhost-only
- The App requests no dangerous permissions beyond INTERNET (plus the notification permission)

## 7. Engineering and Repository

```
agentping/
├── DESIGN.md
├── README.md
├── server/
│   ├── agent-notify              ← Linux/macOS reporter (bash wrapper → body.py)
│   ├── agent-notify.win          ← Windows/Git Bash reporter shell
│   ├── agentping-ntfy-body.py    ← publish + session debounce (all platforms)
│   ├── agent-notify.cmd.example  ← optional Win32 launcher example
│   ├── etc-agentping.conf.example
│   ├── install.sh                ← Linux: /usr/local/bin reporter+body.py + pi extension
│   ├── install-win.sh            ← Windows: ~/bin reporter + body.py + pi / opencode hooks (hooks spawn via Git Bash)
│   ├── install-macos.sh          ← macOS: ~/bin reporter+body.py + pi / opencode hooks
│   └── hooks/
│       ├── pi-extension.js
│       ├── opencode-plugin.js      ← OpenCode 1.x (V1 hooks: chat.message / event / permission.ask)
│       └── opencode-v2-plugin.js   ← OpenCode 2.x (export default { id, setup } + session.step.* / session.execution.*)
                                    installers pick by `opencode --version`  ← claude/codex deferred
├── app/
└── .github/workflows/release.yml
```

Notes: the ntfy `server.yml` / systemd unit, `docs/protocol.md`, and claude/codex snippets can still be added later; **three install scripts** for Windows / Linux / macOS (macOS reuses the Linux reporter) rather than one auto-mixing script.
- Standalone GitHub repo (new, public, same dilfi5h account)
- Build: JDK 17 + AGP 8.7.x + Compose BOM, local Gradle 8.9 invoked directly (same environment as PiPilot); release is R8-minified + resource-shrunk (keep rules: `app/proguard-rules.pro`, deobfuscation map: `app/build/outputs/mapping/release/mapping.txt`); CI follows the setup-java/gradle + actions template
- Signing: **an independent new keystore** (not shared with PiPilot — two apps, two identities); generated at kickoff, uploaded to GH Secrets

## 8. Development Flow (user-approved)

1. Each feature: build a verification package locally → scp to deb's `/dl/` (small packages transfer directly / large ones go through CI-release+deb fetch, the old rules) → **verify on a real device**
2. Only after a real device passes + the user approves → commit/push/tag (semantic `v0.0.x`)
3. Intermediate verification builds use a temporary `v0.0.x-verifyN` tag + temporary Release channel, deleted once the formal one is out (flow already proven on PiPilot v0.0.11)
4. Don't watch CI when CI hasn't changed
5. Workflow action versions are kept on the latest major (2026-10: `actions/checkout@v7`, `actions/setup-java@v6`, `gradle/actions/setup-gradle@v6`, `softprops/action-gh-release@v3`). Note: `setup-gradle@v6` bundles `gradle-actions-caching`, a proprietary component under the Gradle Terms of Use (MIT no longer covers caching); the others are runtime/dependency bumps (Node 24) with no change to the inputs we use — `setup-java@v6` additionally moved to ESM and dropped the legacy `adopt*` distributions, which we don't use (`temurin`)

## 9. Milestones

| Milestone | Content | Acceptance |
|---|---|---|
| M1 server up | ntfy live + subdomain + two tokens; curl publishes → official ntfy App on the phone receives | End-to-end < 2s |
| M2 hooks | agent-notify finalized + pi/opencode wired (claude deferred) | All four states received for real tasks |
| M3 App MVP | WS subscribe + notifications + timeline + settings page | Installs on device, self-heals after process kill, reconnects after network loss |
| M4 polish | Filters / history search / start on boot / notification tiers | Search + host/agent chips + 7-day local retention shipped; boot and notification tiers already in |
