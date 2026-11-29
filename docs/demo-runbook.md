# Demo-Day Runbook

> **Status:** started in Phase 4 with what is known so far; Phase 8 completes it (rehearsals, timings, the metrics
> report). It also keeps the **Later list**: ideas found while building that are not in the frozen design
> ([roadmap, design freeze](07-roadmap.md#design-freeze)).

> **Runbook:** a step-by-step checklist for running the system on the day, written so that whoever presents can follow
> it under pressure, with what to do when something goes wrong.

## 0. Ready from cold: when the call comes

From December the demo can be called at any time, so this section counts back from **"I've just been called"**, not
from a date. **T** = the moment the demo starts. The numbers come from rules measured in Phases 7 and 8:

| Rule | Why | Waiting it costs |
|---|---|---|
| **Settle:** no chaos within **15 minutes** of the cluster starting | Starting the node restarts the data stores; for a few minutes the services log "connection refused", and the agent reads the last 15 minutes of error logs (on 2026-11-28 such errors made it blame the data stores and decline a leak). A release counts as **known-good** only after its pods have been ready 15 minutes in a row within Prometheus' last 12 hours, so after a longer stop the running releases look new for 15 minutes | 15 min, never skipped |
| **Baseline:** about **50 minutes** of bot traffic | The agent compares traffic with "normal": the median request rate of the hour that ended 15 minutes ago. Without it the feed says "no baseline yet"; the decisions come from the error type, the revision and CPU, so they don't change, but the explanations lose "Requests 81.6/s (normal 12.9/s)" | 50 min, can be skipped (see the trade-off) |
| **Budget:** 6 agent actions in any rolling hour, 5-minute cooldown per service | The short demo needs 2 actions and no cooldown on its services; a short rehearsal uses 2 | 0 if nothing ran in the last hour |
| **Market history:** 5 minutes of bot trading | Time travel needs a past to scrub through | 5 min (inside the settle) |

**Keep this true between calls** (the standing state): the last prod rehearsal is followed by `CONFIRM=yes make
k8s-data-reset env=prod`; prod was promoted and its smoke tests passed; `make k8s-prepull` ran with internet; the backup
video is on the laptop's desktop and plays offline; copies of `private/` (sealing key, etcd key, secrets) are off the
laptop; the laptop is charged. The cluster is either **stopped** (`make k8s-down`: frees the memory, nothing to look
after) or kept **warm** (the faster path below).

### Three paths, by how much notice there is

| Path | Notice needed | What it skips | Trade-off |
|---|---|---|---|
| **Cold, recommended** | **about 75 minutes** | nothing | the full checks, the baseline and one short rehearsal on the day's laptop |
| **Cold, minimum safe** | **about 30 minutes** | the 50-minute baseline, the warm-up spike, the rehearsal | the live chaos is the first of the day; the feed's explanations say "no baseline yet" instead of comparing with normal; the panic sell is not proven on that day's laptop first (in the calibration, 1 run in 5 right after a Redpanda restart recovered too slowly) |
| **Warm** | **about 15 minutes** | nothing: the baseline, known-good history and a quiet market are already there | the laptop stays on, plugged in, awake (`caffeinate -dims`) with the cluster and prod's bots running between calls: about 9 GB of Docker's memory held, the fan, and a Mac that isn't restarted for days (swap grows: 116 days of uptime once meant 9.4 GB of swap and stretched every timing). Restart it at least every few days, which costs a 50-minute baseline again, so keep it warm only on days a call is likely. Cassandra keeps every event, so a week of bot trading adds disk and history; seeks stay fast (snapshots), and a data reset clears it |
| **Zero notice** | none | all chaos | §0's last part: the video, the live market and time travel only |

Recommended for December: **stopped by default**; when a call is likely that day, start it in the morning (the warm
path); when it comes cold, the minimum-safe path if there is half an hour, the recommended one if there is more.

### Cold, from the call (T − 75 min; the minimum-safe path skips the lines marked ⏩)

| When | Do | Step |
|---|---|---|
| **T − 75** | Mains power; restart the Mac (step 0), open only Docker and one browser; `caffeinate -dims` | 0, 1 |
| T − 70 | `make k8s-up` (starts the stopped node, data kept; measured 63 s on 2026-11-29). **The 15-minute settle starts now.** Join the hotspot, `make k8s-set-url url=http://$(ipconfig getifaddr en0)`. `make k8s-bots` (prod) and `make k8s-bots-stop env=staging` | 3, 3a, 3f |
| T − 68 | While the internet is still there: `make k8s-prepull` (should pull nothing) | 2c |
| T − 65 | `make k8s-status` (all Synced, QR address right), `make k8s-check c=etcd`, Prometheus' rules less than 10 s behind (§3), the control room shows approval **off** and 6 actions left | 3a |
| ⏩ T − 60 … T − 20 | The baseline builds (50 minutes of bots) | 3 |
| ⏩ T − 25 | Warm-up spike in approval mode (approval on, `make k8s-check c=scale`, **Decline**, approval off) | 3c |
| ⏩ T − 18 | One short rehearsal: `make demo-chaos` (4 min, uses 2 of the 6 actions; the demo needs 2 more, with order-service and market-data's 5-minute cooldowns over by T) | 3d |
| ⏩ T − 12 | **A person:** `CONFIRM=yes make k8s-data-reset env=prod` (33 s) clears the rehearsal's market, so phones start fresh | 3e |
| **T − 10** | `make k8s-test-phone`; `python3 scripts/k8s.py run time_travel_check.py 5 5` | 3b, 4 |
| **T − 8** | Projector: dashboard (`?theme=paper`), control room (F6), Grafana *Incident view*; one real phone scans and orders. From now on: no sync, no promote, no merge, no restart | 5 |
| **T** | The 7-minute script (§2). On the minimum-safe path the first chaos click must be at least 15 minutes after `make k8s-up` | |

The **minimum-safe path** is the bold lines only: T − 30 is the restart, T − 25 `make k8s-up` (the settle ends at
T − 10), then the checks, the phone test and the projector. If the Mac was restarted that morning and nothing else
is open, skip its restart: about 25 minutes.

The **warm path**: the cluster is running with prod's bots (started in the morning, at least 50 minutes before T):
`make k8s-set-url url=http://$(ipconfig getifaddr en0)` (the hotspot's address), staging's bots off, `make
k8s-status`, `make k8s-test-phone`, the projector. Nothing restarts, so there is no settle.

### Zero notice: what is safe to show

Called with no time at all, show what can't misfire, and say so plainly:

1. **The recorded video** (on the desktop, offline): the full chaos sequence and the bad release with the agent's Git
   revert pull request. This is the safest thing to show and the only one that shows chaos.
2. **The live market**, if there are 3 minutes: `make k8s-up` (about 1 minute), `make k8s-bots`, `make k8s-set-url
   url=http://$(ipconfig getifaddr en0)`; the market moves within a minute and phones can join and trade. The
   dashboard, the book, the tape and the leaderboard work at once.
3. **Time travel**, once the bots have traded about 5 minutes: scrub, play, **Verify against live** (the hashes
   match). Older history is there too, but seeks are fast only within the last 24 hours (older moments answer
   `TIME_BEFORE_HORIZON`).
4. **Not chaos.** Never start a scenario within 15 minutes of `make k8s-up`: the agent could read the start-up errors
   as the cause, or treat the running release as new. Play the video's chaos part instead, and offer a live run later.
5. Without the laptop's cluster at all: the README's screenshots and the Grafana and Argo CD pictures in
   `docs/images/`.

## 1. Before the audience arrives

| Step | Command or action | Why |
|---|---|---|
| 0 | **Restart the Mac on the morning of the demo**, then **mains power, nothing else running.** `pmset -g batt` says `AC Power`; `sysctl vm.swapusage` shows little swap in use (well under 1 GB). Quit other apps and dev servers (another project's `npm run dev`, a second IDE, chat apps, browsers with many tabs) and let a pending macOS update wait. While presenting, keep only **Docker and ONE browser** open: the presenter dashboard and the Grafana tabs in it. With the stack and the bots running, `uptime` shows a 1-minute load average of about **4–6**; above 8, find what else is busy (`top -o cpu`) before the audience arrives | A Mac that has not restarted for long swaps: on 2026-11-25, after 116 days of uptime with two browsers and a chat app open, 9.4 GB of swap was in use and the load stayed at 10–14 with the exchange idle; the Docker VM stalled in bursts and every chaos timing came out longer. A restart brought swap down to 0.4 GB. The exchange shares the laptop's 12 cores with everything else on it. On battery macOS slows the CPU: a 60-minute soak on battery measured order p95 615 ms against 281 ms on mains (2026-11-14). A busy Mac stretched Cassandra's pauses from 150 ms to 640 ms and narrows the traffic spike's window: 110 requests/s is calibrated for a quiet laptop (chaos scenarios §3.3). The measurement checks (`make k8s-check c=chaos`, `scale`, `profile`) refuse to run on battery or above load 8 for the same reason |
| 1 | Laptop on power; in a spare terminal run **`caffeinate -dims`** and leave it running until the demo ends | macOS then never sleeps (`-d` display, `-i` idle, `-m` disk, `-s` system on power). A sleeping laptop freezes Docker: on waking, market-data has every missed 5-second candle to close (it saves them in chunks since Phase 4) and the bots' 12-hour sessions may have run out (they sign in again since Phase 4); both recover, but the market stalls meanwhile. `Ctrl+C` ends it |
| 2 | **First** join the phone hotspot, **then** set `PUBLIC_BASE_URL` to the laptop's address on it (`ipconfig getifaddr en0`) | The QR code must point where phones can reach ([developer setup §10](08-developer-setup.md#10-phones-on-a-hotspot-demo-day)); the address belongs to the network, so it is only known once the laptop is on the hotspot |
| 3 | **A person** runs `CONFIRM=yes make demo-reset` | Wipes all data, starts everything and checks the clean start: five empty books, only the seeded accounts, no humans. Rehearsal traders, test accounts and leftover orders are gone, and the leaderboard starts empty. Data-wiping commands are run by a person, never by a script or an assistant |
| 4 | `make bots` | The 20 bots: the market moves and the books fill |
| 5 | Wait at least **5 minutes** | Time travel needs a history to scrub through, and the timeline marks the biggest moves |
| 6 | `python3 scripts/bots_check.py 120` | The market trades at least 5 times a minute per ticker (20 to 50 is normal), the book is two-sided, every price is within ±10% of its reference, nothing crossed, no refused bot order, no 5xx. For a full rehearsal, `python3 scripts/bots_check.py 1800` checks the band over 30 minutes |
| 7 | `python3 scripts/time_travel_check.py 5 5` | Seeks answer fast and all five tickers say "hashes match" against the live engine |
| 8 | `make test-phone url=http://<LAN IP>:5173` | A phone's view over the real address (not a secure context): a MARKET buy reaches Holdings, the tabs work, in both skins. It trades as `load-13`, never on the leaderboard |
| 9 | Projector: `/dashboard?theme=paper` (or `terminal` in a dim room), sign in with the presenter passcode; scan the QR code with one real phone and place an order | The QR box must not warn about localhost |

Do not rebuild or restart containers, sync, promote or merge to `main` once the audience is in: a gateway restart drops every phone's and bot's
connection (the bots are back within about a minute). **Never restart the stack right before presenting**: bring it
up early enough for the warm-up spike below and the 5-minute wait, then leave it running.

### The Kubernetes path (the demo platform: GitOps from Phase 6)

The same steps on the cluster ([developer setup §11](08-developer-setup.md#11-kubernetes-kind)). Run Compose **or**
the cluster, not both (`make down` first): together they do not fit in Docker's memory.

| Step | Command or action | Why |
|---|---|---|
| 0 | Step 0 above: the morning restart, mains power, only Docker and one browser open, little swap, `uptime` about 4–6 with the cluster and bots running | The same reasons; the cluster needs more of the laptop than Compose |
| 1 | `caffeinate -dims` as above; **join the hotspot first** and note the laptop's address (`ipconfig getifaddr en0`) | The QR code needs the address on the network the phones are on |
| 1a | **Days before:** prod runs what was promoted. `make promote s=all` opens the pull request that gives prod staging's tested images (it says "nothing to promote" when they match); merge it with the command it prints (`gh pr merge <n> --merge --admin`), `make sync env=prod`, and check `kubectl get jobs -n prod -l app.kubernetes.io/name=smoke-test` shows every smoke test `Complete` | Prod changes only through a merged promotion pull request; never on demo day itself |
| 2 | **Only for a planned rebuild, on a day no call is likely** (it needs the baseline, the full rehearsals and a data reset afterwards, §0): **a person** runs `CONFIRM=yes make k8s-reset`, then `make platform` (Terraform; answer `yes`), then `make k8s-set-url url=http://<laptop LAN IP>`. On the day itself the cluster is only started (`make k8s-up`) | A clean cluster built from code; Argo CD deploys prod and staging from Git (all Applications `Synced` and `Healthy`: `make k8s-status`). Needs the sealing key's backup in `private/sealed-secrets/` (else the secrets in Git cannot be decrypted) and `secrets.auto.tfvars`; the etcd key in `private/etcd-encryption/` is reused (a new cluster could also start with a new one, which `make platform` makes when there is none). Data-wiping commands are run by a person. Allow about 10 minutes. The address is kept from then on (restarts, syncs, `k8s-bots`) |
| 2a | `make k8s-passcode` | The presenter's passcode for the dashboard: random since Phase 6 (sealed in Git), not the Compose placeholder |
| 2b | **The day before, at home (with internet):** `make k8s-prepull`, then `make k8s-check c=offline` (it must say all passed); `python3 scripts/sealed_secrets.py check --env prod` must not warn about the GHCR token | The hotspot has no internet: every image must already be on the node. The check proves pods restart offline and a trade settles. The token only matters for new pulls, but an expired one is a surprise to avoid |
| 2c | **On the day, before leaving the internet:** `make k8s-prepull` once more (it should pull nothing) | Kubernetes deletes unused images when the disk fills (above 85%); this confirms nothing was removed overnight |
| 3 | `make k8s-bots`, wait 5 minutes for time travel; **after a fresh platform (step 2), let the bots trade at least 50 minutes before the first chaos scenario** | The market moves; time travel has a history. The agent compares traffic with **normal**: the median request rate of the hour that ended 15 minutes ago. That median exists once more than half of that hour had real traffic, about 46 minutes after the bots start on a new Prometheus. Before it the feed says "no baseline yet" (never "normal 0.0/s") and the agent judges load from the error type and CPU alone, so decisions do not change, but the explanations are less telling. A data reset (3e) keeps it: Prometheus is untouched and the bots stop for under a minute |
| 3a | `make k8s-status`: the last lines show the QR code's address and warn if it is localhost or not this laptop's current address | Fix with `make k8s-set-url url=http://<LAN IP>` (only the web pod restarts; no data touched) |
| 3b | `make k8s-test-phone` | A phone's view of prod with prod's own bot secret, as on the Compose path |
| 3c | **Warm-up spike, in approval mode:** in the control room (`/chaos`) press **Turn approval on**; run `make k8s-check c=scale`; it must say PASS (2 replicas above 500 ms, 5 replicas back below it). The agent proposes a fix for the latency alert: press **Decline**. Then **Turn approval off**. If the check fails, wait a few minutes, check step 0, and run it once more | The traffic spike at its calibrated 110 requests/s, once, before anyone watches. In the calibration the only run where 5 replicas did not recover (861 ms) was the first one after Redpanda had restarted; the four after it passed. It stops the bots for about 5 minutes and starts them again. With approval on, the declined proposal uses none of the agent's hourly budget (6 actions) and starts no cooldown, so the demo has all of them (owner, 2026-11-24) |
| 3d | **The full rehearsal set after any change to prod** (a promotion, a rebuild): `make demo-chaos` (the short demo) three times and `make demo-chaos mode=full` once, each all passed, then the data reset (3e); it takes about 80 minutes (6 actions an hour). **On the day of a call, one short run at most** (§0), at least 10 minutes before presenting | The demo's own sequence, with the agent fixing each scenario by itself, on that day's laptop. Each run uses 2–3 of the agent's 6 actions an hour (and the scale-down after a panic sell): after 60 minutes they are all back, and every cooldown is long over. It refuses to run in approval mode. Don't restart a data store within 15 minutes before a run: the agent reads the last 15 minutes of error logs, and on 2026-11-28 Redpanda's restart errors there made it blame the data stores and decline the leak |
| 3e | **After the final rehearsal, once: `CONFIRM=yes make k8s-data-reset env=prod`** (a person runs it). Then let the bots trade **at least 5 minutes** before showing time travel | A brand-new market in prod: the rehearsals' orders, trades, portfolios, test traders and incidents are gone, every account is back at its seed, and the leaderboard is empty. The cluster, Argo CD, the sealed secrets and the images stay, and so do the agent's action log, cooldowns and hourly budget (wiping them would lift the guardrails; owner's decision 9), so the "60 minutes before presenting" rule still holds. Time travel's history starts at the reset. Measured on staging (2026-11-28): **33 s** for the whole reset, all checks passed; a panic right after it was scaled (the running release still known-good, no new ReplicaSet), and the agent's traffic baseline was kept. It checks itself: nothing reserved, every book empty, every account at its seed, no incidents, the agent's budget unchanged |
| 3f | **Before presenting:** `make k8s-bots-stop env=staging` (staging's bots off), and nothing that deploys while presenting: no `make sync`, no `make promote`, no merge to `main` (Argo CD polls Git every 30 s, so a merge that changes `deploy/envs/` starts a sync by itself) | Staging and prod share one node's CPU. On 2026-11-28 a latency alert fired in **staging** while prod synced a promotion, and cleared by itself; during the demo the same load could slow prod or open an incident the audience didn't cause. Staging's bots add load for nothing on the day |
| 4 | `make test-k8s` is **not** for the audience (it starts the bots itself); use `python3 scripts/k8s.py run bots_check.py 120` and `python3 scripts/k8s.py run time_travel_check.py 5 5` | The same checks as the Compose path, through port-forwards |
| 5 | Projector: `http://<LAN IP>/dashboard?theme=paper` and the control room (`/chaos`, F6 CONTROL); a second tab: Grafana `http://localhost:3000`, dashboard *CircuitBreaker — Incident view* (and *Business*) | The control room is where the chaos is started and the agent's fix is watched; the Incident view shows the same scenarios as six large panels with every deploy, experiment and agent action marked. Both say *prod* |
| 6 | Optional demo moment: *Follow an order*: place an order on a phone, paste its correlation ID (or pick one from *Orders placed*) | One order's journey through four services, from one query |

**What `make k8s-data-reset env=<env>` does to each store of that environment** (all of them together: wiping some
but not others would break invariants such as "the money reserved matches the open orders"). Services are stopped by
scaling to 0 and started at the chart's counts, never by a rollout restart, so no new ReplicaSet appears and the
running releases keep their known-good history (the agent's rollback rule).

| Store | Wiped | Kept |
|---|---|---|
| Cassandra `matching_engine` (the event store) | every table: events, snapshots, days, processed commands, publish cursor | the keyspace and its schema |
| Cassandra `order_service` | orders (by id, trader, open, idempotency key), order events, outbox and cursor, processed events | `data_migrations` (a schema step that already ran) |
| Cassandra `market_data` | candles, trades, last prices | — |
| Cassandra `sre_agent` | `incidents`, `incidents_by_day` (the incident history) | `action_log` (the hourly budget and cooldowns), `incident_counter`, `agent_settings` (the approval toggle) |
| Cassandra's volume | — | kept: the agent's log lives in it |
| Postgres `portfolio` | accounts, holdings, reservations, settlements, last prices, processed events, chaos faults (all reseeded at start: 20 bots, 10 load accounts, no humans) | `schema_migrations` |
| Redpanda topics | `orders.v1`, `matching.v1`, `candles.v1` and their `.dlq`, recreated empty; their four consumer groups | `incidents.v1` and its `.dlq` (the agent's own events), chaos-service's group |
| In memory (engine books, read models, bots, chaos-service's experiments, the agent's open incidents) | gone with the scale to 0 | — |
| Prometheus, Loki, Grafana, Argo CD, sealed secrets, images, the operator settings (QR address, bots on/off) | — | all |

If something goes wrong on Kubernetes: `make k8s-status` (pods, Argo CD's Applications, memory); a pod stuck `0/1` →
`kubectl -n prod logs <pod>`; a service misbehaving → `kubectl -n prod rollout restart deployment/<service>` (rolling,
no downtime: two replicas and a 5 s preStop pause; Argo CD ignores restarts). Never `helm` or `kubectl apply` into
prod: Argo CD owns it, and a fix goes through Git (a revert of the bad commit; `make sync` to apply it at once).
Applications still `OutOfSync` long after a commit (Argo CD's controller restarted mid-sync and will not retry that
revision): `make sync env=prod apply=yes`, unless the SRE agent rolled back a release and its revert pull request is
still open.

## 2. During the demo

| Screen | Keys and controls |
|---|---|
| Dashboard | 1–5 choose the ticker shown big; **B** (or the header button) hides or shows the leaderboard |
| Time travel | Terminal: on-screen **F5 TIME TRAVEL**; paper: **Time travel** under the masthead. Drag the timeline or click a ▲ ▼ marker; **Space** plays and pauses; speed 1× to 60×; **Verify against live** for the proof; **L** or **Back to live** |
| Control room | Terminal: on-screen **F6 CONTROL**; paper: **Control room**. Scenarios left (**Start** / **Stop**, **Reset everything**), the agent's live feed right (**Approve** / **Decline** only in approval mode, which stays **off** for the demo), the market strip on top |

### The 7-minute script

Minute by minute from T. The chaos part is exactly the rehearsed short choreography; the minutes around it are
talk, so they can stretch or shrink, the chaos part can't. Start showing the QR code while people sit down, so most
have joined before the clock starts.

| Time | On screen | Do and say |
|---|---|---|
| 0:00–0:40 | Dashboard (paper), QR code | "A stock exchange on this laptop: nine services on Kubernetes, 20 bots trading five companies. Scan the code: you get ₹1,00,000 of play money." |
| 0:40–1:40 | Dashboard: chart, book, tape, leaderboard | Ask everyone to buy one company. Their trades appear on the tape; the leaderboard ranks only people who have traded. "Orders match by price, then time; every change is an event in Cassandra." |
| 1:40–2:40 | Time travel (F5) | Drag back to the biggest ▲ ▼ marker; **Space** to play at 10×; pause; **Verify against live**: "hashes match: the book rebuilt from events equals the live engine's." **L** back to live |
| 2:40 | Control room (F6) | "Now we break it, and an AI agent fixes it. It sees alerts, metrics and logs, never this panel." |
| 2:45 | | **Start Memory leak.** "It grows quietly; its alert comes in about three and a half minutes." |
| 3:05 | Market strip drops, latency rises | **Start Panic sell.** "A traffic spike: order latency climbs past its alert." |
| ≈ 3:40–3:55 | Feed: scale order-service to 5 | Read the agent's one-line reason aloud; the strip recovers |
| ≈ 4:15 | | When Panic sell says **Fixed by the agent** and every ticker has bids again: "your orders will be refused for a minute: that is the circuit breaker", then **Start Portfolio database degraded** |
| ≈ 4:35 | Feed: do nothing, escalate | "It won't touch a database: restarting or scaling can't fix it, so it hands it to a person, and says why." |
| 4:35–6:20 | Grafana *Incident view* (second tab), then back | The marks of each experiment and each agent action; its guardrails on the feed: four tools, 6 actions an hour, 5-minute cooldowns |
| ≈ 6:20–6:35 | Feed: restart market-data-service | The leak's alert fires; the agent restarts it; memory drops |
| ≈ 6:45 | | **Reset everything** |
| 6:45–7:00 | | "Two fixed by itself, one declined on purpose. A bad release and the agent's Git revert pull request are in the recorded video." |

If a step goes wrong: an outcome doesn't come within about 30 s of its usual time → say what was expected, press
**Reset everything**, and play the video's chaos part instead (§3, last row).

**The chaos part of the demo (the short choreography of `make demo-chaos`): about 4 minutes, measured 235–250 s
from the first click to the last outcome on staging (seven runs, 2026-11-27/28; the last two 241 s and 235 s):**

1. **Start Memory leak** (100 MB a minute, the button's default). It grows quietly; its alert comes about 3½ minutes
   later (measured 215–228 s).
2. **20 seconds later, start Panic sell.** The market drops, order latency climbs on the strip, the agent scales
   order-service to 5 (measured 34–49 s after the click) and the strip recovers.
3. **When Panic sell says "Fixed by the agent" and every ticker has bids again (the dashboard's books; within 30 s of
   the panic's last order, which comes about 15 s after the panic stopped), start Portfolio database degraded.** While it runs, every new order is
   refused (the breaker is open), so it must not start before the market has two sides. The breaker opens; the agent
   does nothing and escalates, naming the database. Meanwhile the leak fires and the agent restarts
   market-data-service.
4. **When both have an outcome on the feed, press Reset everything.**

The bad deploy and the Git revert pull request are shown by the recorded backup video (rehearsed with
`make demo-chaos mode=full`), not live: every order-service scenario affects order-service, so chaos-service runs them
one after another, and with the agent's 5-minute cooldown on order-service the full sequence takes about 9 minutes
(measured 542 s on staging, 2026-11-27; 659 s in the prod rehearsal of 2026-11-29, about 2½ minutes of it
the database decline's incident waiting behind a second panic alert: the agent keeps one open incident per
service, so `make demo-chaos` now starts each scenario only once its service is quiet).

### Recording the backup video (on staging, before any call)

The video shows what the live demo leaves out (a bad release, the agent's rollback and its Git revert pull request)
and stands in for the chaos part if the live one fails. Record it on **staging**, so prod's budget and history stay
untouched, and **not while anything runs on prod** (the node's CPU is shared). About 20 minutes of recording, plus
50 minutes of staging's bots before it.

1. **Prepare (T − 55):** `make k8s-bots env=staging`; `make k8s-bots-stop` (prod's bots off: one environment's
   load at a time); nothing rolled out or restarted in staging for the next 50 minutes; step 0's quiet laptop. In
   the staging control room (`http://localhost:8090/chaos`) check: approval **off**, 6 actions left, no cooldowns.
2. **Screen (T − 5):** one browser at 1920×1080 with four tabs: the staging control room; Grafana's *Incident view*
   (`http://localhost:3000`, Environment = staging); Argo CD (`make argocd` prints the address and password) on
   `order-service-staging`; GitHub's pull requests page of the repository. Notifications off (macOS Focus). Record
   the whole screen: Shift-Command-5 → *Record Entire Screen* (with the microphone, if narrating).
3. **Part 1, the full chaos sequence (about 9 minutes):** `make demo-chaos mode=full env=staging label=video`. The
   terminal prints each cue (leak; bad deploy → rollback; panic sell after the cooldown → scale; database degraded →
   decline) and ends with `all passed` and the reset; follow each outcome on the control room's feed, and switch to
   the Incident view once near the end. If it doesn't say `all passed`, record it again after 15 minutes.
4. **Wait for order-service's cooldown** (5 minutes after its last action; the control room counts it down).
5. **Part 2, a bad release from Git (about 8 minutes):**
   - The bad release is already prepared: **PR #41** (branch `video/bad-release`, checked out in `build/wt-video`),
     one change, staging's order-service memory limit 44Mi (it needs about 60 MiB). Don't create the branch again;
     before recording, check it is still open and mergeable: `gh pr view 41 --json state,mergeable`.
   - **On camera:** merge it, `gh pr merge 41 --merge --admin`. Argo CD syncs within about 30 s; Argo CD's tab
     shows the new ReplicaSet; its pod is killed for running out of memory again and again while the old pods
     serve.
   - The agent opens an incident (PodCrashLooping), rolls order-service back through the Kubernetes API, and its
     GitHub App opens a **`git revert` pull request** for that commit (the feed says "Git: …"; GitHub's tab shows
     it). Argo CD shows order-service `OutOfSync`: the cluster runs the old release, Git still says the bad one.
   - **On camera:** open the App's pull request (one file, the revert), merge it with `gh pr merge <n> --merge
     --admin`. Argo CD returns to `Synced` within about 30 s **with no new rollout**: Git now says what already runs.
   - Stop the recording. `git worktree remove build/wt-video` (the branch's working copy; `main` stays checked out).
6. **Keep it:** trim the waiting, export at 1080p, watch it once to the end. One copy on the laptop's desktop (check
   it plays with Wi-Fi off), one off the laptop. Then `make k8s-bots-stop env=staging` and prod's bots back on if
   the laptop stays warm.

Rehearsed on staging on 2026-11-27 (INC-0050, the App's revert PR #25 merged, Synced, no new rollout).

Projector safety: offensive nicknames are refused at join (a word list, [api-gateway README](../services/api-gateway/README.md#nickname-blocklist-projector-safety));
anything that slips through is off the screen with **B**.

## 3. If something goes wrong

| Symptom | Check | Fix |
|---|---|---|
| No trades for a minute | `make status`; `docker compose logs bot-traders` | `make bots-stop` then `make bots` |
| Charts frozen, trading goes on | market-data logs ("saving the read model failed") | `docker compose restart market-data-service`: it rebuilds from the event store |
| Time travel says "busy" | More than 3 traders time-travelling: the presenter keeps a reserved place | Retry; the presenter's request is never refused |
| A rude name on the leaderboard | — | **B** hides it; add the word to the blocklist file after the demo |
| Phones cannot open the QR address, or the QR shows an old address | The laptop rejoined the hotspot: `ipconfig getifaddr en0`; Kubernetes: `make k8s-status` | Compose: `PUBLIC_BASE_URL=http://<LAN IP>:5173 docker compose up -d --no-deps web`; Kubernetes: `make k8s-set-url url=http://<LAN IP>` |
| An order fails on a phone | The toast says why (no connection, the exchange's reason, an exchange error with its HTTP status, or an app error); the laptop's browser console on the same address shows the full error | No connection: the phone left the hotspot. Exchange error: `make status` / `make k8s-status` |
| The agent opens incidents about 10 s late, after the laptop slept (a rehearsal's `make demo-chaos` prints "detect" above about 5 s; normal is 0–5 s) | Prometheus' rule evaluation runs behind its own schedule: on `http://localhost:9090` (Alerts, or Status → Rule health) a group's last evaluation is more than 10 s ago. Not a sign: the gap between Prometheus' scrape of itself and its rules' evaluation stamps, which can read anything up to 10 s on a healthy Prometheus (found 2026-11-28, after a restart that left it at 6.9 s and detect at 1–2 s) | Restart Prometheus: `kubectl -n observability delete pod prometheus-kube-prometheus-stack-prometheus-0` (its data is on a volume and survives, the agent's traffic baseline and release history too). Found on 2026-11-27: after a night's sleep every alert became visible about 10 s after its own firing time (detect 11–14 s); after the restart, 0–5 s. Step 0's morning restart avoids it |
| The cluster does not come back after `make k8s-up` or a Docker restart: `kubectl` times out, Argo CD and every service are down | `docker exec circuitbreaker-control-plane crictl ps -a --name kube-apiserver`: the API server keeps exiting; its log says "error reading encryption provider configuration file" | The etcd encryption key is missing or changed (ADR-0022). Put the backed-up `private/etcd-encryption/encryption-config.yaml` back, byte for byte (`make k8s-check c=etcd` compares it with the node's once the API answers); the API server starts within about a minute. Never make a new key for a running cluster: with another key every Secret is unreadable |
| `make platform` says REFUSED: it would delete the cluster | `infra/kind/cluster.yaml` changed (a kind cluster can't change in place) | Planned rebuilds only, never on demo day: a person runs `CONFIRM=yes make k8s-reset`, then `make platform` |
| Something is broken and there is no time to fix it | — | Fall back to the last known-good version (§4) |
| The live chaos part goes wrong in front of the audience | An outcome is more than about 30 s late, or the feed shows something else | Say what was expected, press **Reset everything**, play the backup video's chaos part (§2). Don't retry live: the agent's cooldowns and budget would make a second run behave differently |

### Restoring a backup over live data (a person, only if the data is lost)

Backups are taken with `make k8s-backup env=prod` (into `private/backups/prod/<UTC time>/`) and proven with `make
k8s-restore-drill env=staging`. Restoring over live data replaces it, so a person runs these, with the environment's
services scaled to 0 first (as `make k8s-data-reset` does). A restore of staging's 66 MB dump inside the Postgres
container needed more than its 256 MiB limit (found by the first drill), so for the restore write
`postgres: {resources: {limits: {memory: 768Mi}}}` in `deploy/envs/<env>/postgres.yaml` (within the namespace's
ResourceQuota) and set it back after:

```bash
B=private/backups/prod/<UTC time>
# Postgres: drop and recreate the database from the dump
kubectl -n prod exec -i postgres-0 -- pg_restore -U postgres -d portfolio --clean --if-exists < $B/portfolio.dump
# Cassandra: for each table of a keyspace, TRUNCATE it, then load the snapshot's files into it
kubectl -n prod exec -i cassandra-0 -- tar xzf - -C /var/lib/cassandra/restore < $B/cassandra.tar.gz
kubectl -n prod exec cassandra-0 -- nodetool import <keyspace> <table> /var/lib/cassandra/restore/<keyspace>/<table dir>/snapshots/<tag>
```

Then start the services at the chart's counts. The tag is in the backup's `manifest.json`.

## 4. Fallback: the last known-good version

Annotated Git tags mark versions that were verified end to end. Falling back changes the code, not the data, so it
takes minutes, not a reset, as long as the data is from the same tickers. On GitHub these tags can be neither
deleted nor moved, by anyone, and only the owner creates a new one (tag rulesets, tested 2026-11-26: deployment doc
section 4), so a tag still names exactly the code that was verified.

| Tag | Verified | Runs on |
|---|---|---|
| **`v0.8-demoable`** (preferred) | Phase 8: the Kubernetes security hardening ([ADR-0022](adr/0022-kubernetes-security-hardening.md): outgoing traffic denied by default, Pod Security `restricted`, the RBAC audit, the image-scan fixes, backups with a restore drill, secrets encrypted at rest in etcd), the leaderboard ranking only traders who have traded, the DORA report, and this runbook's ready-from-cold routine; plus everything in `v0.7-demoable`. **Prod runs the agent and chaos** (the Phase 7 images, promoted in PRs #28 and #31). **Verified on prod** (2026-11-29, a rebuilt cluster): 9 of 9 smoke tests in both environments, every etcd secret encrypted, the warm-up spike in approval mode, the full sequence (659 s) and the short demo three times (252–270 s), all passed. Same tickers and snapshot tables as `v0.7-demoable`; its only schema change is an added Postgres index, so `v0.7-demoable` can still read its data | Compose **and** the GitOps cluster |
| `v0.7-demoable` | Phase 7: chaos-service with four scenarios and the control room, the SRE agent (the model picks one of four tools, guardrails in code, the rule-based fallback, approval mode, the Git revert step), the Grafana *Incident view*, `make demo-chaos` and `make k8s-data-reset`; plus everything in `v0.6-demoable`. CI green (run 46142381070). **Verified on staging** (the short demo 235–250 s over seven runs, the full sequence 542 s, the evaluation 69 of 69). **At this tag prod still runs the Phase 6 images** (`a3e1a35f85c2`: no agent, no chaos): falling back to it takes the agent out of prod. Same tickers and snapshot tables as `v0.6-demoable` | Compose **and** the GitOps cluster |
| `v0.6-demoable` | Phase 6: the platform from `make platform` (Terraform), Argo CD deploying both environments from Git, Sealed Secrets, CI images on GHCR (prepulled for the offline hotspot), the first prod release through `make promote` (PR #12, 9 of 9 smoke tests); plus everything in `v0.5.3-demoable`. CI green. Same data as `v0.5.3-demoable` | Compose **and** the GitOps cluster |
| `v0.5.3-demoable` | Cassandra sized for its container, the bounded snapshot tables (`book_snapshots_by_hour`, a 24-hour time-travel horizon), the traffic spike calibrated to 110 requests/s, plus everything in `v0.5.2-demoable`; CI green. **Before GitOps:** on Kubernetes it runs only on a cluster made by `make k8s-up` (a person resets the GitOps cluster first) | Compose **and** Kubernetes (`make k8s-up`) |
| `v0.5.2-demoable` | The professional ticker names (CALVERA, KORVIN, ASTRYX, HELIOR, TAVIRA), plus everything in `v0.5.1-demoable`; CI green. **Cannot read the new snapshot tables:** `v0.5.3` moved the engine's snapshots to `book_snapshots_by_hour` and dropped `book_snapshots`, so this version's engine finds no snapshot and rebuilds every book from all its events (correct, but slow on a long history). A person resets first | Compose **and** Kubernetes |
| `v0.5.1-demoable` | Phones ordering over the hotspot address (`make test-phone` on a LAN IP), the tab bar, the QR address kept on Kubernetes, CI green. **Old ticker names:** it cannot read data made with the new ones, so a person resets first | Compose **and** Kubernetes |
| `v0.4-demoable` | Phase 4: time travel, leaderboard; phone ordering over the LAN did **not** work yet (only on the laptop). Old ticker names, as above | Compose only (Kubernetes came in Phase 5) |

**Compose:**

```bash
make down                                         # stops the containers; volumes (data) are kept
git switch -c demo-fallback v0.8-demoable         # a branch at the tag (the working tree must be clean)
PUBLIC_BASE_URL=http://<LAN IP>:5173 make up      # builds that version's images
make bots
```

**Kubernetes (the GitOps cluster):** Argo CD deploys what Git says, so falling back means pointing Argo CD at the tag.
Nothing is built: the tag's image tags are the GHCR images already on the node (`make k8s-prepull`).

```bash
make platform revision=v0.8-demoable              # Terraform: 1 change (the Applications' target revision); answer yes
make sync env=prod                                # don't wait for the 30-second poll; then make sync (staging)
make k8s-status                                   # every Application Synced and Healthy at the tag
```

`make k8s-up` cannot be used for this: it refuses to deploy into namespaces Argo CD manages. Bots and the QR address
are operator settings outside Git and stay as they were.

Back to the latest: `git switch main`, then `make up` (Compose) or `make platform revision=main` (Kubernetes). If a
later version changed how data is stored and the old version cannot read it, **a person** runs `CONFIRM=yes make
demo-reset` (Compose) or `CONFIRM=yes make k8s-reset` then `make platform` (Kubernetes) first; data-wiping commands
are never run by a script or an assistant.

## 5. The Later list

Found while building, outside the frozen design, to reconsider in Phase 8 or after the course. Its first two items
were built instead: an index of each trader's open orders (Q-07 `status=open` read the whole order history; the
`open_orders_by_trader` table, pre-chaos hardening PR, 2026-11-14), and pruning the engine's snapshots, which grew one
Cassandra partition per ticker to 2 GB in 19 hours (profiling PR, 2026-11-23: one partition per ticker per hour,
thinned, a 24-hour time-travel horizon; [event sourcing](03-architecture/04-event-sourcing-and-cqrs.md#snapshots)).

**Triage, Phase 8 (2026-11-28).** Resolved since they were noted: CI skips image builds and end-to-end tests for
documentation-only changes (PR #18: 10.0 → 2.3 minutes); listing open orders no longer reads a trader's whole history
(PR #7); the leaderboard no longer ties every newcomer at the top: it ranks only traders who have traded and counts
the rest (PR #29); outgoing connections are denied by default, each component allowed only what it calls (PR #32,
[ADR-0022](adr/0022-kubernetes-security-hardening.md)). Kept as known limitations:

- **The phone's F-key tabs in the terminal skin scroll to a section of one page**; they are not separate pages.
  Everything a trader needs is on that page, and changing the phone's navigation this close to the demo would risk
  more than it gives ([web README](../web/README.md)).
- **A one-off readiness timeout in Phase 1** (a service run on the host against Compose's data stores answered
  `/readyz` slowly once, about 3 s) was not reproduced in three later requests. Readiness itself changed in
  PR #17 (ready once the service can answer, without waiting for its consumer); no further action.
- **LocalStack** (the optional `localstack` Terraform module, ADR-0015): not built; nothing depends on it.
- **Scan the deployed images on a schedule.** CI scans an image when it is built; a CVE published later for an image
  that has not changed shows only on the next pull request (which scans all nine). A weekly job scanning the tags in
  `deploy/envs/` would catch it sooner.
- **Correlate concurrent alerts on one service into one incident.** The agent keeps one open incident per service,
  so a second, different failure there waits until the first closes (148 s in the prod rehearsal of 2026-11-29). The
  fix attaches a new alert to the open incident and gives the next round both alerts
  ([SRE agent design §11](03-architecture/05-sre-agent-design.md#a-known-limit-one-open-incident-per-service)).
  It changes the incident aggregate, a guardrail and the evaluation, so not in demo week.

## Common questions

**Q: Why reset everything before a demo?**
A: `make demo-reset` gives every rehearsal and the demo the same starting state: no test accounts on the leaderboard,
no orders left from earlier runs, an empty history. A script checks that state, so we know rather than hope.

**Q: Why `caffeinate`?**
A: A laptop that sleeps pauses every container. The system recovers on waking (Phase 4 fixed the two ways it used to
freeze), but the audience would see a stalled market. `caffeinate -dims` keeps macOS awake for as long as it runs.

**Q: Why does the runbook care about mains power and other apps?**
A: Everything runs on one laptop, so the exchange's speed depends on what else that laptop is doing. We measured
it: on battery, order latency more than doubled; with other apps busy, Cassandra's pauses stretched four times; and
the traffic spike's rate (110 requests/s) only separates 2 replicas from 5 on a quiet Mac. Checking `uptime` takes
seconds and turns "it was slow on the day" into something we can rule out beforehand.

**Q: Why a warm-up spike before the audience arrives?**
A: Measured: in the calibration, the one run where 5 replicas did not bring latency back below 500 ms was the first
after Redpanda had restarted; the next four passed. Running the spike once beforehand both warms the system and proves,
on that day's laptop, that the scenario will resolve, so the live run is not the first one.

**Q: Why is the live chaos sequence shorter than the rehearsed one?**
A: Every scenario but the leak affects order-service, and two experiments may run at once only on different
services, so they go one after another; after the agent acts on order-service it may not act there again for 5
minutes (a guardrail nobody can lift at run time). The full sequence, with the bad deploy, therefore takes about
9 minutes (542 s measured). The live demo has 7 minutes in all, so it shows the leak, the panic sell and the database
decline overlapping (about 4 minutes: 235–270 s measured on staging and prod) and the bad deploy with its Git revert on a recorded video.

**Q: Why run the warm-up spike in approval mode?**
A: The agent would scale order-service itself, using one of its six actions an hour and starting the 5-minute
cooldown just before the demo. In approval mode it only proposes; the presenter declines, and nothing is used.

**Q: Why run Compose or the cluster, not both?**
A: The cluster with monitoring uses about 4.3 GiB of process memory and Compose about 1.8 GiB, plus Docker's page
cache. Together they crowd an 11 GB Docker allocation, and a demo must not run short of memory.

**Q: Why tag "demoable" versions?**
A: A tag names a commit that was verified end to end, so on the day there is a known-good version one command away.
Later phases (chaos, the SRE agent) change a lot; if one breaks something just before the demo, we fall back instead
of debugging in front of an audience.

**Q: What is the "Later list" for?**
A: The design is frozen until Phase 7, so ideas found while building are written down instead of built. Each entry
says why it waits, so the decision can be revisited with the reason in front of us.

**Q: What is the least notice the demo needs?**
A: About 30 minutes from cold, and the 15 of them after the cluster starts can't be skipped: the data stores'
start-up errors must leave the agent's 15-minute log window, and the running releases must count as known-good
again. The recommended 75 minutes add the 50-minute traffic baseline, a warm-up and one rehearsal; a laptop kept
warm needs about 15. With no notice at all, the video shows the chaos and the live market shows everything else.
