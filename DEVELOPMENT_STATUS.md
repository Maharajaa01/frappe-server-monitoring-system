# Server Monitoring: development status

Last updated: 2026-12-01

## Environment (inspected)

| Item | Value |
|---|---|
| Frappe / ERPNext | 15.113.4 / 15.115.0 (version-15), Python 3.12.3, Node 20 |
| Bench | `~/dreamtech-bench`, production (nginx + supervisor + gunicorn `--preload`), `developer_mode: 1` |
| Sites | `admin.dreamtechsolution.com` (central), `bbacademy.dreamtechsolution.com`, `bbacademy-erp.dreamtechsolution.com` |
| App installed on | admin site only |
| Host | vmi3419440, Ubuntu 24.04, 4 vCPU, 7.8 GiB RAM, 144 GiB root disk |
| Libraries used | psutil 5.9.8 (already in the bench env); agent transport is stdlib only |

## Architecture

```
agent (python -m server_monitoring.agent, one per VPS, no frappe import)
  psutil sample every N s -> SQLite spool -> HMAC-signed HTTPS POST (batched, backoff)
        |
        v
admin site: server_monitoring.api.agent.ingest (Guest + signature, rate limited)
  -> Server Metrics rows (history) + Server.latest_snapshot (current state)
  reply carries settings and any storage rescan an administrator requested

agent storage thread (every 6 h by default, or on request; one scan at a time)
  one `du` pass over the bench + information_schema per site -> signed POST
        |
        v
admin site: server_monitoring.api.storage.ingest_storage
  -> Monitored Site (current) + Site Storage Snapshot (history) + Server.storage_snapshot

agent service-check thread (every 120 s by default; one at a time)
  Redis INFO + RQ keys, SHOW GLOBAL STATUS, GET /api/method/ping per site, TLS expiry,
  listing of each backups folder -> signed POST
        |
        v
admin site: server_monitoring.api.services.ingest_services
  -> Monitored Site (status) + Site Health Check (history) + Service Metrics (history)
     + Server.services_snapshot
        |
        v
/monitor (Vue 3 app, installable PWA) <- server_monitoring.api.* (role-gated)
/app/server-monitor (old desk page) now only redirects to /monitor
```

- Collection cadence (agent, `Monitoring Settings.sample_interval_seconds`) is independent of
  dashboard refresh (`dashboard_refresh_seconds`). Opening the dashboard never triggers collection.
- If the central site is down the agent keeps sampling and buffers up to 20,000 samples on disk.
- Access: role `Server Monitoring Admin`, assigned to nobody, so Administrator only for now.

## Layout

```
server_monitoring/
  agent/                 standalone agent: config, signing, spool, transport, runner,
                         collectors/system (per minute), collectors/services (every 2 min),
                         collectors/storage (slow schedule)
  agent/tests/           unit tests that need no site
  api/auth.py            agent request authentication, rate limit, value validation
  api/agent.py           metrics ingest       api/storage.py     storage report ingest
  api/services.py        service-health ingest
  api/dashboard.py       read APIs: overview, history, sites, storage, rescan requests
  api/health.py          read APIs: Redis and jobs, database, backups, site availability
  permissions.py  tasks.py (heartbeat check, retention purge)  setup/provision.py
  server_monitoring/doctype/   Server, Monitoring Agent, Server Metrics, Monitoring Settings,
                               Monitored Site, Site Storage Snapshot, Site Health Check,
                               Service Metrics
  server_monitoring/page/server_monitor/   redirect to /monitor
  alerts.py              alert evaluation (scheduler, every 2 minutes)
  api/alerts.py  api/summary.py  api/analytics.py   alerts, status rail, growth + reports
  www/monitor.py + monitor.html (built)    entry page of the Vue app, role-checked
  www/monitor-sw.js (built)                service worker, served at the site root
  public/frontend/ (built)                 JS, CSS, fonts, icons, manifest
frontend/                Vue 3 + Vite source: src/views, src/components, sw-template.js
deploy/                  systemd unit and no-root cron keepalive for the agent
```

## Phase status

| Phase | Status | Notes |
|---|---|---|
| 1 Foundation | Done, tested | 4 DocTypes, role, page with full navigation, audit trail (track changes) on Server / Agent / Settings |
| 2 Server monitoring | Done, tested | CPU (total, per core, load), RAM, swap, disks, disk I/O, network, uptime, processes, history charts |
| 3 Site discovery and storage | Done, tested | discovery, per-site breakdown, database logical size, bench/app sizes, largest files and folders, manual rescans. Growth charts by day/month are Phase 5; snapshots are already being stored for them |
| 4 Redis, workers, availability, database, backups | Done, tested | Redis INFO, RQ queues/workers/failed/running jobs, scheduler, per-site HTTP check with failure type and certificate expiry, MariaDB status, largest tables, backup state. Authenticated API checks are not built |
| 5 Analytics, growth estimates, reports | Done, tested | growth by day and month, straight-line disk fill estimate (labelled as an estimate, refuses under 3 days of data), 7 reports with date range, CSV export, print-to-PDF |
| 6 Alerts | Done, tested | 15 conditions, one alert per problem, auto-resolve, cooldown reopen, acknowledge/resolve, in-app notifications, optional email. WhatsApp is not built |
| 7 PWA | Done, tested | Vue app at /monitor, manifest, icons, service worker scoped to /monitor, offline shell with dated last snapshot, update prompt. No Frappe core or nginx changes |
| Claude terminal | Done, tested | Claude Code in an app's folder from the PWA (site → app → Ask Claude). See below |
| 8 PWA telemetry, multi-server reports | Not started | telemetry needs a script on customer sites plus consent settings; server selection exists in the UI state but there is no second server to test with |

Navigation entries for unbuilt sections show "Not built yet"; no placeholder numbers anywhere.

## What was tested (2026-11-10, on this VPS, real data)

- Agent unit tests: 15 pass (`../../env/bin/python -m unittest server_monitoring.agent.tests.test_agent`).
  They include root-disk figures against `df -B1` and memory against `/proc/meminfo`.
- Ingest endpoint, end to end over HTTP with real signatures: valid batch stored; exact replay,
  tampered body, wrong secret, unknown agent, stale timestamp and malformed agent id all get 401
  with no traceback; re-sent samples are deduplicated; junk samples discarded; oversize batch 400.
- Outage: with the site unreachable the agent buffered and backed off, then delivered the backlog
  and picked up the server-side sampling interval. A second agent instance exits on the lock.
- Permissions: Guest and a non-admin System User are refused by every dashboard method and have
  no read permission on any of the 4 DocTypes.
- Scheduled jobs `mark_stale_agents` and `purge_old_metrics` run directly.
- UI in headless Chromium at 320, 375, 390, 430, 768, 1024, 1440 px on five views: no horizontal
  overflow, no text under 10.5 px, no console errors; drawer navigation and chart tooltip work;
  dark theme rendered.

### Phase 3 (2026-11-10 to 11-12)

- Agent tests: 19 pass. New ones build a throwaway bench and check discovery (assets/, config-less
  folders and symlinks are ignored), sizes against `du -s`, that a site name cannot select a path
  outside the bench, that an unreadable directory reports "unknown", and that no password leaks.
- On the real bench: every site folder total equals `du -sxB1` exactly; the admin site's stored
  database size equals a direct information_schema query.
- Manual rescans (one site, and full) requested from the dashboard were picked up and cleared.
- Permissions: Guest refused by all five new methods.
- UI at the seven widths on sites list, site detail, storage, overview: no overflow, no console
  errors; sort, search, empty-search state and row navigation exercised. Loaded on the live URL.
- 26 hours of continuous history with no gap over 3 minutes, including a 19-hour delivery outage
  (see below) that the agent rode out by buffering 1,132 samples.

### Bug found by the long run

Frappe's `rate_limit` decorator can leave its counter without an expiry when a client calls about
once per window. After 120 requests the agent got HTTP 429 until the cache was cleared. Replaced
with an atomic limiter in `api/auth.py`; tested for the burst case and for a stuck counter.

### Phase 4 (2026-11-12)

- Agent tests: 23 pass. New ones cover failure classification (DNS, refused connection, an HTTP 503
  from a local test server counted as an application error and not a network failure), backup
  listing (interval, missing folder, corrupt newest file flagged, file contents never read into the
  report) and Redis being down (reported, password in the URL never reported).
- Against real hosts: an expired-certificate host classified as `tls`, a non-Frappe site as `application`.
- On the real bench: Redis ports read from `common_site_config.json` (13000 cache, 11000 queue);
  the admin site's largest table and its size equal a direct information_schema query.
- Permissions: Guest refused by all five health methods; unknown site and bad range refused.
- UI at the seven widths on Redis & Workers, Database Analytics, Backups, sites list, site detail
  and overview: no overflow, no console errors. The per-site HTTP check switch was turned off and on.
- Live: service reports from the running agent are stored by the production workers.

### Vue frontend, alerts, analytics, PWA (2026-11-12)

- Frontend: Vue 3.5 + vue-router + Vite 5, IBM Plex Sans bundled locally. 43 KB of JS gzipped.
  Build: `cd frontend && yarn build` (or `bench build --app server_monitoring`).
- Headless Chromium on 14 views at 320, 375, 390, 430, 768, 1024, 1440 px and 844x390 landscape:
  no horizontal overflow, no text under 11 px, no touch target under 38 px on phones, no console
  errors. Sorting, search, row navigation, range switch, chart tooltip, CSV download, phone
  tab bar and More sheet exercised. Light and dark themes rendered.
- PWA on the live URL: manifest served as JSON with 192/512/maskable icons; service worker active
  with scope /monitor; its cache holds 36 files, none under /api and no rendered page (the cached
  shell carries no CSRF token); offline launch shows the last overview with its timestamp and an
  offline notice; other views say they need a connection; recovers when back online.
- Alerts: lifecycle run against real state with the disk threshold lowered for the test only:
  created and notified once, deduplicated, acknowledged, re-notified on escalation, auto-resolved,
  reopened without notifying inside the cooldown, new alert after it, manual resolve. With a silent
  agent only the agent alert is evaluated (nothing is resolved on stale data). Test alerts removed.
  The scheduled evaluator raised and resolved two real queue-backlog alerts on its own overnight.
- Growth: estimate logic checked on known inputs (insufficient / stable / growing). All 7 reports
  return rows from real data; bad report names and date ranges refused; Guest refused everywhere.
- Access: Guest is redirected to login (302); a signed-in user without the role gets 403.

### Configuration moved into the Vue app (2026-11-12)

- Settings are edited in `/monitor/settings` (form generated from the DocType, so new fields appear
  automatically); servers are added and edited in `/monitor/servers`; agents are enabled, disabled
  and given secrets in Settings. `api/admin.py` saves through the documents, so validation and
  version history are the same as in the desk. The app no longer links to any desk form.
- Tested: invalid values refused with the form kept open, unknown keys ignored, a real save and
  restore (two versions recorded), duplicate and malformed server names refused, a secret issued
  once for a throwaway agent and never listed again, Guest refused by all six methods. The live
  agent's secret was verified unchanged. Both screens at the seven widths with no overflow.
- Alert notifications now open `/monitor/alerts`.

### Site actions: clear cache, restart (2026-11-12)

- Two actions per site, on the site page and in the sites list. They are the only things in the
  product that change anything, so: a fixed list of two (`agent/actions.py`), run by the agent and
  never by the web process, only when the agent's own config has `"allow_actions": true` (off by
  default; switched on for this server), the site must be one the agent found on disk, and every
  request is a Site Action record with who asked, when and the result.
- Restart is bench-wide: Frappe has no per-site restart. It sends SIGHUP to this bench's gunicorn
  master (graceful: new workers start, old ones finish their requests). Refused if it was done in
  the last two minutes, and refused by the agent if it cannot identify exactly one web server.
  Background (RQ) workers are not restarted.
- A request the agent does not collect within 3 minutes expires and is never run late.
- Tested: 26 agent tests pass (unknown actions and site names refused, actions off unless the
  config says literal true, restart against a throwaway gunicorn replaces every worker and keeps the
  master alive). A real cache clear on the admin site ran end to end in 6 seconds. Guest refused;
  unsigned agent poll gets 401. Buttons, confirmations and layout checked in the browser.
- NOT tested: pressing Restart against the live web workers. It was blocked as interference with
  production. The restart code path is covered only by the throwaway-server test.

### Sites and apps: new site, get app from GitHub, install app (2026-11-18)

- `/monitor/bench` ("Sites and apps"): create a site, get an app from GitHub, list bench apps,
  follow each request's live output. Site page: "Install an app". Same Site Action pipeline as
  clear cache / restart: the web process records the request, the agent runs it.
- Agent side (`agent/bench_ops.py`, `agent/helpers/`): only when the agent config has BOTH
  `"allow_actions": true` and `"allow_bench_changes": true`. `db_root_password` (needed for new
  sites) and `github_owners` (allowlist) live only in `~/.config/server-monitor/agent.json`; the
  agent reports what is allowed and the bench's apps on each poll (`Server.bench_info`).
- New site: `frappe.installer._new_site` via a helper; passwords go on stdin, never argv, and are
  masked in the output. The admin password is a Password field, deleted once handed to the agent.
- Get app: shallow clone outside the bench, checks it is a Frappe app, its required_apps are on
  the bench, and a `uv pip install --dry-run` would not remove/change any installed package;
  then bench's own `App.get()/install(restart_bench=False)` (no sudo/supervisor restart). The UI
  then offers a server-wide graceful web restart.
- Install app: database backup first, then `install-app`.
- One bench operation per server at a time; output streamed every ~5 s; a Running op with no
  progress for 5 minutes expires. After new site / install the agent rescans storage.
- Going live needs root: the UI shows DNS + `sudo -H bench setup lets-encrypt <site>` steps.
  bench regenerates `config/nginx.conf`; the hand-added `kakachi.dreamtechsolution.com` block
  (no site folder) would be dropped, so the steps back the file up first.
- Tested: 17 new agent tests (inputs, switches, secrets never logged, real helper against a
  throwaway bench failing at DB login, dependency dry-run refuses a changed package against
  the real env), 26 old tests pass. Get-app preflight against real GitHub (frappe/wiki passes,
  bad branch and existing app refused, nothing written to apps/). 42/42 API checks on a private
  gunicorn (guest refused, validation, hand-over, one-at-a-time, password deleted, expiry, junk
  agent input). UI at 320/390/768/1440 + off state: no overflow, flows work.
- Bug found in testing: uv writes one line in several pipe writes; the log treated each piece as
  a line, so the dependency guard could miss a downgrade. Log now buffers partial lines.
- NOT tested: an actual site creation (no MariaDB root password on hand) or an actual get-app /
  install-app on this production bench. First real use should be watched.

### Framework traps found

- `frappe.get_all` silently drops fields whose name contains `_seen`. Alert fields are
  `first_detected` / `last_detected` for that reason.
- `frappe.Redirect` defaults to a permanent 301; the entry page raises `frappe.Redirect(302)`.
- nginx serves `.webmanifest` as octet-stream here, so the manifest is `manifest.json`.
- A URL whose last path segment ends in `.com` is treated by Frappe as a static file (404), so the
  site page is `/monitor/site?name=<site>` rather than `/monitor/sites/<site>`.
- Live check after a graceful worker reload (2026-11-12 09:50): all 14 views opened directly by URL,
  twice each, with no failed request and no console error; all three sites answered their ping.

## Not tested / known gaps

- No Frappe-side unit tests yet: the only sites on this bench are production, and `bench run-tests`
  on them is unsafe (it runs other apps' `before_tests`). Needs a scratch site (MariaDB root needed).
- Landscape orientation and real touch devices not checked; only viewport emulation.
- 30-day ranges and retention purge of real old rows cannot be observed until data ages.
- A non-JSON body sent with `Content-Type: application/json` gets Frappe's own 500 before app code runs.
- Database size on disk is not available: `/var/lib/mysql/<schema>` is not readable by `frappe`.
  The dashboard says so instead of showing a number. Granting the agent read access would fix it.
- `/tmp` size covers only what the agent's user can read.
- Numeric columns in Frappe are NOT NULL, so "not measured" sizes are stored as -1 and converted
  back to unknown by the API. Reports built directly on these DocTypes must filter `>= 0`.
- Site checks run on the same VPS as the sites. They exercise DNS, nginx, TLS and the app, but
  cannot see a failure of the path from the internet to the server.
- Only the newest service report is kept while the central site is unreachable, so site-check
  history has a gap for that period (server metrics are buffered in full).
- Authenticated API health checks (stored credentials) are not built; the check is the public
  `/api/method/ping`.
- Slow queries are a server-wide counter. Individual statements are not collected (the slow query
  log is OFF on this server and the agent has no privilege to read it).
- "Failed jobs" is what RQ still holds in its failed registry, not a count over a fixed period.
- Alert email has not been sent for real (no recipients are configured); in-app notifications were.
- Not tested on a physical phone or in Safari/Firefox; install prompt and splash screen were not
  exercised, only the manifest and service worker they depend on.
- PDF export is the browser's print dialog with a print stylesheet, not a server-generated file.
- The site-down alert needs two failed checks in a row, so it fires 2 to 4 minutes after an outage starts.
- Offline, the last overview (host name, IP, process names) is kept in the browser's localStorage
  until sign-out or a 401/403. Nothing else is stored on the device.
- DocTypes were synced with `frappe.model.sync.sync_for("server_monitoring")`, not a full
  `bench migrate`, to avoid running other apps' pending patches on the admin site.

## Compatibility notes

- `developer_mode` is 1 on a production bench. Frappe then includes tracebacks in error responses.
  The ingest endpoint avoids this for its own rejections; turning developer mode off is recommended.
- No passwordless sudo for `frappe`: the agent currently runs from `deploy/agent-keepalive.sh`
  (started by hand; it will not survive a reboot until the cron line or the systemd unit is installed).
- Chart time axes assume the MariaDB session time zone equals the site time zone (true here: both IST).
- gunicorn workers cache imported modules. After changing Python code: `sudo supervisorctl restart
  dreamtech-bench-web: dreamtech-bench-workers:` (or `kill -HUP` the gunicorn master for a graceful reload).

## Deploy

```
cd ~/dreamtech-bench
cd apps/server_monitoring/frontend && yarn install && yarn build && cd ~/dreamtech-bench
bench --site admin.dreamtechsolution.com migrate        # or sync_for, see above
sudo supervisorctl restart dreamtech-bench-web: dreamtech-bench-workers:
bench --site admin.dreamtechsolution.com execute server_monitoring.setup.provision.provision_local_agent
sudo cp apps/server_monitoring/deploy/server-monitor-agent.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now server-monitor-agent
```

Without root: add `* * * * * ~/dreamtech-bench/apps/server_monitoring/deploy/agent-keepalive.sh` to the crontab.
Agent log: `~/.local/state/server-monitor/agent.log`. Config: `~/.config/server-monitor/agent.json` (0600).

## Rollback

1. Stop the agent: `pkill -f "server_monitoring.agent"` (and remove the cron line / `systemctl disable --now`).
2. To pause without removing anything: untick *Enabled* on the Monitoring Agent.
3. To remove the data: delete the four DocTypes' records, or `bench --site admin.dreamtechsolution.com
   uninstall-app server_monitoring` (drops only this app's DocTypes). Customer sites were never touched.
4. Code: `git checkout 43c9d07` in `apps/server_monitoring`, then restart the bench processes.

### Claude terminal (2026-12-01)

Open Claude Code on the phone in `apps/<app>` of this bench: Sites → a site → Installed
applications → Ask Claude, or "Claude terminal" in the menu.

```
PWA (xterm.js, key bar, compose box)
  -> POST server_monitoring.api.terminal.*  (long-poll read, 20 s; ordinary HTTPS, no nginx change)
  -> Unix socket ~/.config/server-monitor/terminal.sock (0600, peer uid checked)
  -> terminal daemon (python -m server_monitoring.terminal, no frappe import, started on
     demand by the first open, exits after 15 idle minutes) owns the PTYs
```

- SSH password login is off on this server (`PasswordAuthentication no`), so the gate is a
  separate terminal password: hash in `__Auth` (doctype/name Monitoring Settings, field
  terminal_password). Setting or removing it needs the login password. Unlock is bound to the
  Frappe session and lasts 15 minutes after the last keystroke; 5 wrong passwords lock it for
  everyone for 15 minutes. Needs the monitoring role and System Manager.
- The daemon only runs `claude` or `claude --continue`, in a folder directly under apps/
  (symlinks and paths refused). Clean environment: only HOME/PATH/locale/TERM plus an
  ANTHROPIC_API_KEY or proxy if set. At most 4 terminals; 2 MB of output kept per terminal and
  replayed on reconnect; a terminal no one has looked at for 4 hours is closed.
- Terminals survive the phone locking or leaving the page. Claude's own permission settings
  (`~/.claude/settings.json`) apply, the same as over SSH.
- Audit: `logs/server_monitoring.terminal.log` (unlocks, failures, open/close),
  `logs/server-monitor-terminal.log` (daemon).
- Tested: 4 daemon unit tests (`python -m unittest server_monitoring.terminal.tests.test_daemon`);
  API over HTTP on a private gunicorn (locked → 423, wrong password counted, foreign session and
  `../` app refused, prompt → Claude reply in about 2 s, close, lock); headless Chromium as an
  iPhone 13 through site → Ask Claude → unlock → prompt → reply → close, no overflow at 390 px.
