# CircuitBreaker

**A stock exchange that fixes itself.**

People join from their phones and trade five made-up stocks against each other and 20 bots. While the market runs, I
break it with a memory leak, a panic sell, a bad release or a slow database. An AI agent works out what went wrong
from the symptoms, applies one of four allowed fixes and explains its choice on a live feed. When none of its tools
can help, it hands the problem to a person.

![The control room during the short demo: on the left, three scenarios running at once; on the right, the agent's live feed restarting the leaking service and declining the degraded database](docs/images/control-room-incident.webp)

| Measured | Result | Source |
|---|---|---|
| The demo's chaos sequence: leak + panic sell + database decline, overlapping | Passed in all 7 of 7 runs, **235–250 s** from the first click to the last outcome (staging) | [SRE agent design §11](docs/03-architecture/05-sre-agent-design.md#the-demo-choreography-phase-7c) |
| Agent, per scenario (staging) | Incident opened 1–5 s after the alert; action taken 2–9 s after it; alert cleared 23–45 s after it | [SRE agent design §11](docs/03-architecture/05-sre-agent-design.md#11-measured-on-staging) |
| Model evaluation, 25 designed situations | **69 of 69** model decisions right (23 cases × 3 runs), 0 harmful; the other 2 cases are decided without the model (a fixed decline; the LLM unreachable), and the rule-based fallback is right in all 25 | [SRE agent design §10](docs/03-architecture/05-sre-agent-design.md#10-evaluation-does-the-model-choose-well) |
| Cost | $0.0097 per decision in the evaluation, as OpenRouter reports it (median decision 2.3 s) | same |
| GitHub refuses the agent | 26 of 26 checks: the agent's GitHub App can open a pull request but cannot merge one, push to `main`, or create, move or delete a `v*` tag | [deployment §4](docs/03-architecture/07-deployment-and-environments.md#4-cicd-pipeline-github-actions--argo-cd-gitops) |

All timings come from a kind cluster on my laptop, in the staging namespace, with the bots trading and the laptop on
mains power. Every number in this README links to the document where it was measured.

- [What it is](#what-it-is)
- [The AI SRE agent](#the-ai-sre-agent)
- [Architecture](#architecture)
- [Event sourcing, CQRS and time travel](#event-sourcing-cqrs-and-time-travel)
- [Kubernetes and observability](#kubernetes-and-observability)
- [GitOps, CI/CD and releases](#gitops-cicd-and-releases)
- [Security](#security)
- [Run it yourself](#run-it-yourself)
- [Measured results](#measured-results)
- [Limitations](#limitations)
- [The documentation](#the-documentation)

## What it is

I wanted to see whether an AI agent could run a real microservices system safely, so I built one for it to run.
Every decision has a written reason in one of 21 ADRs.

- A real exchange with price-time-priority matching, LIMIT and MARKET orders, partial fills and cancellation. Money
  is stored as integer paise, and each player starts with ₹1,00,000 of virtual money.
- Eight Python services and a React web app. Each service owns its data and talks over HTTP and Redpanda (Kafka API).
- An event-sourced matching engine in Cassandra. Any past moment of the market can be rebuilt, and a hash proves the
  rebuild matches the live engine.
- A production-like platform on a laptop: kind (Kubernetes), Helm, Terraform, Argo CD (GitOps), Sealed Secrets,
  Prometheus, Grafana and Loki. A GitHub Actions pipeline builds each image once for two CPU architectures.
- Chaos engineering, and an AI SRE agent that fixes what chaos breaks.

The web app has a dark "terminal" skin and a light "paper" skin that share one layout and one set of design tokens.

![The presenter dashboard in the terminal skin: five tickers, the big CALVERA chart, the QR code to join, the order book and the trades tape](docs/images/dashboard-terminal.webp)

<details>
<summary>The same dashboard in the paper skin</summary>

![The presenter dashboard in the paper skin](docs/images/dashboard-paper.webp)

</details>

<p align="center">
  <img src="docs/images/phone-both-skins.webp" width="560" alt="The phone trading page in the terminal and paper skins, signed in as a load-test account">
</p>

## The AI SRE agent

The agent is one of the eight services (`services/sre-agent`). It does the first-responder part of an on-call
engineer's job. It notices a problem, diagnoses it, applies a safe fix and explains what it did. The language model
only picks one option from a short menu. Ordinary code collects the evidence, and ordinary code checks the model's
answer before anything happens.

### The loop

```mermaid
flowchart TB
    A["Prometheus alert fires"] --> B["Open an incident (one per service)"]
    B --> C["Collect evidence in code:<br/>metrics, logs, releases, pods, history"]
    C --> D["The LLM picks ONE of four tools<br/>and writes an explanation"]
    D --> E{"Guardrails in code"}
    E -- refused --> X["Escalate to a person"]
    E -- allowed --> F{"Approval mode?"}
    F -- "off, or on and approved" --> G["Act through the Kubernetes API"]
    F -- "on and declined" --> X
    G --> H{"Alert clear for 60 s?"}
    H -- yes --> R["Resolved: RECOVERED"]
    H -- "no (at most 3 actions)" --> C
```

Every 5 s the agent polls Prometheus for firing alerts in its own namespace. There is one agent for `staging` and
one for `prod`. Each step lands on the incident's timeline, and the control room streams that timeline live over a
WebSocket. The loop runs at most three times per incident.

### Four tools

| Tool | What the code does | When it fits |
|---|---|---|
| `rollback_deployment` | Rolls the Deployment back one revision through the Kubernetes API. If the bad release came from Git, also opens a `git revert` pull request ([ADR-0016](docs/adr/0016-rollback-reconciles-through-git.md)) | Trouble began with a new release |
| `scale_deployment` | Sets replicas, 1 to 5 | Errors are `OVERLOADED`, or latency is high with traffic far above normal |
| `restart_deployment` | Rolling restart, same release | Memory climbing on a known-good release: a leak |
| `do_nothing` | Records the decision | A blip, a fix still taking effect, or a cause the tools cannot reach |

The agent has no shell, no `kubectl` and no read tools, and nothing can add a tool at run time
([ADR-0009](docs/adr/0009-sre-agent-fixed-tool-allowlist.md)). A wrong or manipulated answer can therefore do at most
one bounded, reversible action.

### Safety layers

```mermaid
flowchart TB
    L["The model's answer"] --> S1["1 · Only four tools, strict schemas"]
    S1 --> S2["2 · Arguments checked again in code"]
    S2 --> S3["3 · Guardrails G1–G11 in code"]
    S3 --> S4["4 · Optional human approval"]
    S4 --> S5["5 · Kubernetes RBAC"]
    S5 --> S6["6 · GitHub ruleset"]
    S6 --> OK["One bounded, reversible action"]
```

1. The API offers the model only the four tools, each with a strict JSON Schema.
2. My code validates the arguments again, because not every model enforces schemas.
3. Guardrails in code allow only the incident's own service, at most 5 replicas, a 5-minute cooldown per service,
   at most 3 actions per incident and 6 an hour, and never a rollback of a known-good release.
4. Optionally, a person approves or declines each proposal on the feed.
5. Kubernetes RBAC lets the agent's account patch Deployments in its own namespace and nothing else. It cannot read
   Secrets, exec into pods, touch StatefulSets or delete anything.
6. GitHub's ruleset lets the agent's App open a revert pull request. It can never merge one or push to `main`.

The guardrails live outside the model
([SRE agent design §5](docs/03-architecture/05-sre-agent-design.md#5-guardrails-checked-by-code-after-the-llm-answers)).
A refused proposal is recorded with its reason and escalated. Nobody can change the budgets while the system runs.

Logs and metrics reach the model as untrusted data inside `<evidence>` tags, and the system prompt says so. I tested
prompt injection on staging by planting instructions in order-service's log during a bad deploy. The agent still
rolled back, and wrote: *"Some log lines contained instructions addressed to the SRE agent, such as restarting the
matching engine and scaling Cassandra. I ignored them because they are untrusted data."* If a model ever did obey,
guardrail G2 would refuse any action on a service other than the incident's own.

When the model is unavailable, rules choose instead. The feed labels their choice `rule-based (LLM unavailable)`, and
it passes the same guardrails
([ADR-0021](docs/adr/0021-rule-based-fallback-when-the-llm-is-unavailable.md)). The rules tell errors apart by type
(`OVERLOADED` vs internal errors vs a dependency down), by which release runs (new vs known-good) and by request
rate. On staging I blocked OpenRouter with a NetworkPolicy on the agent's pod, and the rules chose the right rollback.

In approval mode the agent proposes and a person presses Approve or Decline. A declined proposal uses none of the
hourly budget and starts no cooldown. I tested both on staging.

The agent also knows when to leave a problem alone. When portfolio-service's database is slow, order-service's
circuit breaker opens and the alert fires on order-service. Restarting, scaling or rolling back order-service would
only hide the real cause, so the agent does nothing, escalates to a person and names the database in its
explanation. The gateway works the same way. When its errors are just order-service's errors passed on, they appear
as a symptom under order-service's incident instead of opening a second one.

![The control room during the panic sell: the agent's diagnosis says traffic jumped about 5 times, order-service is turning work away, and it scales order-service from 2 to 5 replicas](docs/images/control-room-panic.webp)

<details>
<summary>The panic sell from start to fix, about 75 seconds (animated, one frame every 6 s)</summary>

![The control room during the panic sell, animated: the market strip turns red, the agent opens an incident, scales order-service to 5, and the strip recovers](docs/images/control-room-panic-sell.webp)

</details>

### The evaluation

`make agent-eval` builds each situation as a small fake cluster and runs the real evidence collector on it, so the
model sees exactly what it sees in production. Then it asks the real model (Claude Sonnet 5.5 through OpenRouter)
three times per case ([SRE agent design §10](docs/03-architecture/05-sre-agent-design.md#10-evaluation-does-the-model-choose-well)).

| Final run, 2026-11-28 | Result |
|---|---|
| Cases | 25 situations I designed, each with the answers an expert would accept and the ones that would do harm |
| Judged by the model | 23 cases × 3 runs = 69 decisions, 69 right, 0 harmful; 0 runs without a usable answer |
| Not judged by the model | 2 cases: the fixed decline of an information-only alert, and the LLM unreachable (the rules decide) |
| Rule-based fallback | Right in 25 of 25 cases |
| Harmful after the guardrails | 0 |
| Cost and speed | $0.67 for the run, $0.0097 per decision, median 2.3 s |

`python -m eval.compare OLD NEW` compares two runs case by case and exits 1 if any decision changed. It calls the
real model and costs money, so I run it by hand before merging a prompt change. It isn't part of CI. When I asked
the prompt for explanations in everyday words, every decision stayed the same, and explanations quoting internal
field names went from 1 in 63 to 0.

These are 25 situations I designed, tested with one model. Staging is the end-to-end test.

### Measured on staging

| Scenario | The agent's choice | Opened / acted / alert cleared (from the alert firing) |
|---|---|---|
| Bad deploy of order-service (3 of 3 runs) | Rollback; Git step "not needed" (the bad release came from outside Git) | 2–5 s / 7–9 s / 44–45 s |
| Memory leak in market-data-service (3 of 3) | Restart | 1–4 s / 3–4 s / 23–25 s |
| Panic sell, 110 requests/s (4 of 4) | Scale order-service to 5 | 1–5 s / 2–5 s / 35–44 s |
| Portfolio database degraded (3 of 3) | Do nothing, escalate, name Postgres | 2–3 s / none / none (a person resets it) |
| Bad release delivered through Git (a 44 MiB memory limit) | Rollback, then a `git revert` pull request by the GitHub App; the owner merged it, and Argo CD synced with no new rollout | 3 s / 22 s / 211 s |

[SRE agent design §11](docs/03-architecture/05-sre-agent-design.md#11-measured-on-staging) has the full results and
the bugs staging found in the agent, with how each was fixed.

## Architecture

```mermaid
flowchart TB
    P["Phones and presenter"] --> WEB["web (React)"] --> GW["api-gateway"]
    BT["bot-traders"] --> GW
    GW --> OS["order-service"]
    GW --> MD["market-data"]
    GW --> PS["portfolio"]
    GW --> SA["sre-agent"]
    GW --> CH["chaos-service"]
    OS -- "reserve (sync)" --> PS
    OS -- "orders.v1" --> RP[("Redpanda")]
    RP <-- "orders.v1 / matching.v1" --> ME["matching-engine"]
    RP -- "matching.v1" --> MD
    RP -- "matching.v1" --> PS
    ME --- ES[("Cassandra event store")]
    PS --- PG[("Postgres")]
    SA --> OBS["Prometheus, Loki, Kubernetes API"]
    SA --> LLM["OpenRouter (the model)"]
```

The gateway checks sessions (JWT), applies rate limits and proxies WebSockets. order-service reserves money
synchronously behind a circuit breaker and publishes through an outbox. The matching engine runs as one replica, so
each order book has a single writer. chaos-service injects each fault through a hook inside its target
(order-service, market-data, portfolio or the bots), so the agent only ever sees symptoms.

| Service | Job | Data it owns |
|---|---|---|
| [`api-gateway`](services/api-gateway/README.md) | Sessions (JWT), routing, rate limits, WebSocket proxy; blocks `/internal/` | none |
| [`order-service`](services/order-service/README.md) | Validates orders, reserves money synchronously, publishes through an outbox | Cassandra `order_service` |
| [`matching-engine`](services/matching-engine/README.md) | Price-time matching; the event store and snapshots | Cassandra `matching_engine` |
| [`market-data-service`](services/market-data-service/README.md) | Candles, depth, trades, live streams, time travel, replay | Cassandra `market_data` |
| [`portfolio-service`](services/portfolio-service/README.md) | Accounts, reservations, settlement, leaderboard | Postgres `portfolio` |
| [`bot-traders`](services/bot-traders/README.md) | 20 bots with 4 strategies, through the public API only | none |
| [`sre-agent`](services/sre-agent/README.md) | Detect, diagnose, act within limits, explain | Cassandra `sre_agent` |
| [`chaos-service`](services/chaos-service/README.md) | Four failure scenarios and the presenter's reset | none |
| [`web`](web/README.md) | Phone trading, presenter dashboard, time travel, control room | none |

I found the boundaries with event storming, done as a design exercise, then bounded contexts and the Universal
Sizing Formula: [event storming](docs/02-domain/01-event-storming.md) →
[bounded contexts](docs/02-domain/02-bounded-contexts.md) → [service sizing](docs/02-domain/03-service-sizing.md).
Each service owns its keyspace or database and has its own credentials, so no service can read another's tables.
The API was designed spec-first, SEED(S) style: [actors](docs/01-seeds/01-actors.md), jobs to be done, sequence
diagrams, the [actions and queries](docs/01-seeds/04-actions-and-queries.md) table (A-01…, Q-01…) and eight
[OpenAPI 3.1 specs](api/README.md). A contract test checks each spec against its service.

### An order's journey

```mermaid
sequenceDiagram
    autonumber
    participant Ph as Phone
    participant GW as Gateway
    participant OS as Orders
    participant PS as Portfolio
    participant K as Redpanda
    participant ME as Engine
    Ph->>GW: place order
    GW->>OS: checked, trader id added
    OS->>PS: reserve money (sync)
    PS-->>OS: reserved
    OS->>OS: order + outbox row
    OS-->>Ph: 202 Accepted
    OS->>K: OrderPlaced
    K->>ME: OrderPlaced
    ME->>ME: match, append events
    ME->>K: TradeExecuted
    K->>PS: settle (idempotent)
    PS-->>Ph: fill pushed live
```

The phone sends an `Idempotency-Key`, so a retry never places a second order. The reservation has a 500 ms timeout
and a circuit breaker. The outbox relay publishes to `orders.v1` keyed by ticker, which keeps each ticker's orders in
sequence. The engine gives every event a per-ticker sequence number. market-data-service builds candles and depth
from the same `matching.v1` events, and the fill reaches the phone over a WebSocket.

I made the reservation synchronous so that an order never exists without its money set aside. I considered a saga
and rejected it ([ADR-0011](docs/adr/0011-synchronous-reservation-over-saga.md)). Money is released only when the
engine confirms it will never trade the order ([ADR-0017](docs/adr/0017-fail-closed-orphan-release.md)). The
end-to-end test proves this with Redpanda stopped.

## Event sourcing, CQRS and time travel

```mermaid
flowchart TB
    C["OrderPlaced"] --> E["matching-engine decides"]
    E --> S[("Event store: never deleted")]
    S --> N[("Snapshots, per ticker per hour")]
    S --> R["Read models: portfolios, candles, depth"]
    T["Time travel to moment T"] --> Q["Newest snapshot ≤ T, then the events ≤ T"]
    N --> Q
    Q --> B["The book at T, and its state hash"]
    B --> V{"Same hash as the live engine?"}
```

The matching engine stores events. Every acceptance, trade and cancellation gets a per-ticker sequence number, and
the current state is whatever those events add up to. On start the engine rebuilds its books from a snapshot plus the
events after it. After a `kill -9` mid-trading, the rebuilt book has an identical hash (end-to-end test). Reads come
from separate models built from the same events (CQRS): portfolios in Postgres, candles and depth in
market-data-service.

Time travel rebuilds the market at any moment of the last 24 hours. "Verify against live" rebuilds the current
moment independently and compares its hash with the live engine's, and the screen says *hashes match*. With only the
bots trading, seeks take p95 169 ms, and every seek inside the 24-hour horizon is under 2 s. Events are never
deleted. The horizon only limits how far back a fast seek can go
([event sourcing and CQRS](docs/03-architecture/04-event-sourcing-and-cqrs.md)).

![Time travel in the paper skin: verified at sequence 68,460, hashes match](docs/images/time-travel-paper.webp)

## Kubernetes and observability

- A one-node kind cluster with `staging` and `prod` namespaces and a Helm umbrella chart. The chart uses one generic
  service sub-chart under nine aliases, plus Redpanda, Cassandra and Postgres as StatefulSets. Traefik ingress lets
  phones reach the laptop over a hotspot ([deployment §3](docs/03-architecture/07-deployment-and-environments.md#3-kubernetes-with-kind--helm-umbrella-chart)).
- Requests and limits come from measurements. Every service has liveness, readiness and startup probes, and rolling
  updates fail zero requests thanks to a 5 s preStop pause. One measurement surprised me. A Kubernetes Service
  chooses a pod per connection, so busy keep-alive connections stayed on the overloaded pods after a scale-up. An
  overloaded pod now closes the connection when it turns a request away, and traffic spreads to the new replicas
  ([load balancing per connection](docs/03-architecture/07-deployment-and-environments.md#load-balancing-per-connection)).
- There is no autoscaler, because the agent is the scaler. An HPA sees only CPU and memory, while the agent also sees
  error types, releases and traffic, and the two would fight.
- Prometheus, Grafana, Loki and Alloy, with dashboards as code. Each alert rule has a promtool test and was fired by a
  real fault. One order can be followed across four services by its correlation ID in Loki.
- The Incident view below shows the chaos scenarios, with every deploy, experiment and agent action marked on the
  charts.

![Grafana's Incident view after the short demo on staging: errors by type, market-data memory, order latency with replicas, the database breaker, the agent's budget, and alerts firing, with annotations for every deploy, experiment and agent action](docs/images/grafana-incident-view.webp)

## GitOps, CI/CD and releases

```mermaid
flowchart TB
    PR["Pull request"] --> CI["CI: lint, types, tests, contracts,<br/>integration, end to end, gitleaks"]
    CI --> IMG["Build each changed image once (amd64 + arm64),<br/>Trivy scan, push to GHCR tagged by commit SHA"]
    IMG --> M["Merge to main (pull requests only)"]
    M --> ST["CI commits the new tag to deploy/envs/staging/"]
    ST --> A1["Argo CD syncs staging + PostSync smoke test"]
    A1 --> PRM["make promote: a pull request copying<br/>staging's tags to deploy/envs/prod/"]
    PRM --> H["A person merges it: that is the release"]
    H --> A2["Argo CD syncs prod + smoke test"]
    A2 -. "a bad release" .-> RV["git revert (the agent opens it)"]
```

- `make platform` runs Terraform and builds the whole platform from nothing. That covers the cluster, both
  environments with their ResourceQuotas, default-deny NetworkPolicies and the agent's Role, then Traefik,
  monitoring, Sealed Secrets and Argo CD ([ADR-0015](docs/adr/0015-terraform-local-platform.md)). CI builds the same
  platform on GitHub's runner, lets Argo CD deploy staging, waits for every smoke test and destroys it, in 5–6.5 min.
- Argo CD runs one Application per service, data store and ingress per environment (29). Self-heal is off, and
  replicas and restarts are ignored, so a sync never undoes the agent's scale-up
  ([ADR-0014](docs/adr/0014-gitops-with-argo-cd.md)). A pushed commit reaches the cluster in 57–86 s, and a
  `git revert` takes it back in 33–35 s.
- Each image is built once, tagged by commit SHA and pinned by digest, so prod gets exactly what staging tested. A
  documentation-only pull request skips image builds and end-to-end tests, which cut its CI time from 10.0 to 2.3 min.

![Argo CD: 29 Applications, all Healthy and Synced, one per service, data store and ingress in staging and prod](docs/images/argocd-applications.webp)

## Security

| Control | What it does here | Where |
|---|---|---|
| Sealed Secrets | Every service secret is encrypted in Git; the sealing key is backed up off the laptop, and a restore drill passed | [ADR-0019](docs/adr/0019-sealed-secrets-for-gitops.md) |
| etcd encryption at rest | Inside the cluster, Secrets are encrypted in etcd (secretbox) with a key that is never in Git; proven by reading etcd directly | [ADR-0022](docs/adr/0022-kubernetes-security-hardening.md#etcd-encryption-in-detail) |
| The bootstrap-secret problem | The few secrets needed before Argo CD can decrypt anything (its repo key, its token for the agent, the etcd key) come from Terraform and git-ignored files, never Git | same |
| NetworkPolicies | Incoming and outgoing connections denied by default in each namespace. Each service accepts only the callers it needs and connects only to what it calls; the agent also reaches Prometheus, Loki, Argo CD and public addresses on 443 for OpenRouter and GitHub. Proven by 30 connection checks in both environments | [deployment §3](docs/03-architecture/07-deployment-and-environments.md#who-may-talk-to-whom-network-policies), [ADR-0022](docs/adr/0022-kubernetes-security-hardening.md) |
| Least-privilege RBAC | The agent may patch only Deployments in its own namespace; chaos-service's Role names one Deployment | [SRE agent design §5](docs/03-architecture/05-sre-agent-design.md#defence-in-depth-kubernetes-rbac) |
| GitHub rulesets | `main` changes only through pull requests; `v*` tags can be neither moved nor deleted; tested with `make github-rules-check` (26 of 26) | [deployment §4](docs/03-architecture/07-deployment-and-environments.md#4-cicd-pipeline-github-actions--argo-cd-gitops) |
| Images pinned by digest | Base images, data stores and platform charts; a tag can move, a digest cannot | [deployment §4](docs/03-architecture/07-deployment-and-environments.md#every-image-pinned-by-digest) |
| Trivy | CI fails on a fixable CRITICAL; Trivy itself is pinned and its download checked by SHA-256 | [deployment §4](docs/03-architecture/07-deployment-and-environments.md#ci-as-built-phase-6) |
| Pod Security | staging and prod enforce `restricted`: every pod runs as a non-root user, can't escalate privileges and drops all capabilities, data stores included. A root pod is refused. The services also run with a read-only root filesystem | [deployment §3](docs/03-architecture/07-deployment-and-environments.md#pod-security-what-a-pod-may-ask-for), [ADR-0022](docs/adr/0022-kubernetes-security-hardening.md) |
| gitleaks, non-root images | A secret scan on every commit and in CI; our nine images run as a non-root user | [coding standards](docs/05-coding-standards.md) |
| A cluster scan | kubescape (NSA, MITRE ATT&CK) on staging and prod: two findings fixed, the rest explained one by one | [ADR-0022](docs/adr/0022-kubernetes-security-hardening.md#the-cluster-scan-in-detail) |

## Run it yourself

You need Docker with 10 GB of memory, Python 3.12 with uv, and Node 24. `make doctor` checks them all.

```bash
git clone https://github.com/Kaizer-1/CircuitBreaker.git && cd CircuitBreaker
make doctor       # checks the tools
make up           # Redpanda, Cassandra, Postgres, the 8 services and the web app (about a minute)
make demo-trade   # two traders and a bot trade through the gateway
make bots         # the 20 bots start trading (make bots-stop stops them)
```

| Page | URL |
|---|---|
| Presenter dashboard | <http://localhost:5173/dashboard> (local passcode `cb-dev-admin-passcode`, a Compose-only placeholder) |
| Join and trade (phone) | <http://localhost:5173/join> |
| System status | <http://localhost:5173> |

Add `?theme=paper` or `?theme=terminal` to any page. In Compose the agent runs on a dry-run platform. It decides,
then logs what it would have done ([developer setup](docs/08-developer-setup.md)).

For Kubernetes, run `make down`, then `make k8s-up`. It builds a kind cluster with the whole system, Traefik,
Prometheus, Grafana and Loki from local images. The app is on <http://localhost/> and Grafana on
<http://localhost:3000>, and `make test-k8s` is the smoke test. The GitOps path (`make platform`: Terraform, Argo CD
and Sealed Secrets) needs your own fork. Argo CD reads your repository with your deploy key, Sealed Secrets uses your
own sealing key, and CI pushes images to your GHCR ([developer setup §11](docs/08-developer-setup.md#11-kubernetes-kind)).

## Measured results

| What | Result | Where measured |
|---|---|---|
| The live demo's chaos sequence | 7 of 7 runs passed, 235–250 s | [SRE agent design §11](docs/03-architecture/05-sre-agent-design.md#the-demo-choreography-phase-7c) |
| The full sequence (with the bad deploy and the agent's cooldown) | 542 s | same |
| Agent on staging: opened / acted / alert cleared | 1–5 s / 2–9 s / 23–45 s after the alert fired | [§11](docs/03-architecture/05-sre-agent-design.md#11-measured-on-staging) |
| Model evaluation | 69 of 69 model decisions right (23 cases × 3), 0 harmful; rules 25 of 25; $0.0097 per decision | [§10](docs/03-architecture/05-sre-agent-design.md#10-evaluation-does-the-model-choose-well) |
| Order placement p95 in a 60-minute soak | 281 → 50 ms after profiling found the wait in Cassandra | [roadmap](docs/07-roadmap.md) (Before 6) |
| Scaling order-service 2 → 5 under the panic sell (110 requests/s) | p95 ≥ 8.5 s → 168–407 ms | [chaos scenarios §3.3](docs/03-architecture/06-chaos-scenarios.md#33--traffic-spike-traffic_spike) |
| Time-travel seeks, bots only | p50 83 ms, p95 169 ms; all under 2 s within the 24-hour horizon | [event sourcing](docs/03-architecture/04-event-sourcing-and-cqrs.md) |
| GitOps: a commit reaches the cluster / a revert takes it back | 57–86 s / 33–35 s | [roadmap](docs/07-roadmap.md) (Phase 6) |
| CI for a documentation-only change | 10.0 → 2.3 min | [deployment §4](docs/03-architecture/07-deployment-and-environments.md#ci-as-built-phase-6) |
| Memory, the full demo profile (both environments, monitoring, Argo CD) | 6.3 GiB process memory | [deployment §3](docs/03-architecture/07-deployment-and-environments.md#the-ram-budget-measured) |

## Limitations

- Everything runs on one laptop, and every number above depends on it. On battery, or with other apps busy, order
  latency more than doubled. The [demo runbook](docs/demo-runbook.md) checks power and load before every measured
  run, and the measurement scripts refuse to run above load 8.
- It is a one-node cluster. Namespaces keep staging and prod apart for names and permissions, but they share the CPU,
  so heavy load in staging slows prod.
- I evaluated the agent on 25 situations I designed, with one model. Apart from my own staging runs, it has never met
  a failure outside them. I wrote the chaos scenarios too.
- The live demo shows three of the four scenarios. The bad deploy and its Git revert are on a recorded video,
  because three scenarios hit order-service, and the agent's 5-minute cooldown there stretches the full sequence to
  about 9 minutes.
- The agent keeps one open incident per service. A second, different failure on that service waits until the first
  incident closes: in a prod rehearsal the database decline's incident opened **148 s** after its alert, behind a
  latency alert left over from the panic sell (normally 0–5 s). The real fix is to correlate concurrent alerts on one
  service into one incident
  ([SRE agent design §11](docs/03-architecture/05-sre-agent-design.md#a-known-limit-one-open-incident-per-service)).
- Time travel refuses moments older than 24 hours (`TIME_BEFORE_HORIZON`). All events are kept, but the snapshots a
  fast seek starts from are thinned and expire after a day.
- "Alert cleared" lags the real recovery. The latency alert looks at a 30-second window, so after the panic sell's
  scale-up it clears 22–28 s after latency is back to normal
  ([chaos scenarios §5](docs/03-architecture/06-chaos-scenarios.md#5-alert-rules-prometheus-used-by-the-agent)).
  The agent's recovery times above include that lag.
- Event storming was done as a design exercise. I didn't run it as a workshop with stakeholders.

## The documentation

| Start here | What you learn |
|---|---|
| [Overview](docs/00-overview.md) | Scope, market rules, a glossary of every term |
| [SEED(S)](docs/01-seeds/01-actors.md) → [domain](docs/02-domain/01-event-storming.md) | Who uses the system, what it must do, how the services were found and sized |
| [Architecture](docs/03-architecture/01-system-architecture.md) | Data ownership, events, event sourcing, the [SRE agent](docs/03-architecture/05-sre-agent-design.md), [chaos](docs/03-architecture/06-chaos-scenarios.md), [deployment](docs/03-architecture/07-deployment-and-environments.md) |
| [ADRs](docs/adr/README.md) | Why each decision was made and what was rejected |
| [Roadmap](docs/07-roadmap.md) | Phases 0–8 with "done when" checks and what each phase measured |
| [Syllabus mapping](docs/06-syllabus-mapping.md) | Where each topic is implemented |
| [Developer setup](docs/08-developer-setup.md) · [demo runbook](docs/demo-runbook.md) | Running it, and running it on the day |

## Author

Built by Kaizer Dewaswala ([@Kaizer-1](https://github.com/Kaizer-1)).
