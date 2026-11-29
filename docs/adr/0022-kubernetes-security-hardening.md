# 0022 — Kubernetes Security Hardening (Phase 8)

> **Status:** Accepted (owner's decision, 2026-11-28). Built in steps, each checked against the short demo on
> staging before it reaches prod; the table below says which steps are done.

## Context

By Phase 7 the platform already had several layers: Sealed Secrets in Git (ADR-0019), default-deny **ingress**
NetworkPolicies with each service's callers listed, least-privilege RBAC for the SRE agent and chaos-service,
images pinned by digest and scanned by Trivy, non-root containers. Writing the README showed the gaps plainly:

- **Outgoing connections were open.** The default deny covered incoming connections only, so any pod could connect
  anywhere, the internet included. A compromised service could exfiltrate data or reach the API server.
- **Pod security was by convention.** The chart sets non-root users, no privilege escalation and dropped
  capabilities for the services, but nothing in the cluster *enforced* it, and the data stores set none of it.
- **Secrets were plain in etcd.** Sealed Secrets protects Git; inside the cluster, Kubernetes stores Secrets only
  base64-encoded unless the API server encrypts them.
- **No audit of permissions, no scan of the cluster, no tested backups** of the data stores.

The owner also teaches Kubernetes security, so the project should show these controls working, not only describe
them. Nothing may break the demo.

## Decision

| Step | What | Status |
|---|---|---|
| **Egress** | Default-deny egress in both namespaces (Terraform `environment` module, `deny_egress_environments`); each component's own egress policy allows DNS, the components in its namespace it calls on their own port, the API server on 6443 (agent and chaos-service only), and for the agent Prometheus, Loki, Argo CD's server and public addresses on 443 (`charts/circuitbreaker/templates/_egress.tpl`, switched on per environment by `global.egressPolicies`) | ✅ Done 2026-11-28: staging, then prod |
| **Pod Security Admission** | Namespaces labelled by Terraform: staging and prod enforce, warn and audit `restricted`; argocd enforces `restricted`; local-path-storage `baseline`; observability and traefik stay `privileged` on purpose (Grafana Alloy reads the node's log files through hostPath volumes; Traefik binds the node's ports for the phones), warned at `baseline`. The data stores and their init jobs run as their image's user (Cassandra and Postgres 999, Redpanda 101) with no privilege escalation, all capabilities dropped and the RuntimeDefault seccomp profile (`charts/circuitbreaker/templates/_security.tpl`, switched on per environment by `global.podSecurityRestricted`) | ✅ Done 2026-11-28: staging, then prod |
| **etcd encryption at rest** | An `EncryptionConfiguration` for Secrets on the API server; proven on a throwaway kind cluster first (a Secret read straight from etcd: plaintext before, `k8s:enc:` after), then applied to the real cluster through a rebuild the owner runs. The encryption key is a bootstrap secret: never in Git, created reproducibly by `make platform`, backed up in the private folder like the sealing key, with a restore note in the runbook | In progress |
| **RBAC audit** | `make k8s-check c=rbac` asks the API server, as each ServiceAccount (`kubectl auth can-i --as`), what it may do: the agent what its four tools need and no delete, exec, Secrets, StatefulSets, RoleBindings, network policies, nodes or other namespace; chaos-service one Deployment by name; every other service nothing. It also checks that only the agent and chaos-service mount an API token: the data stores mounted the default account's token, unused, and no longer do | ✅ Done 2026-11-28: 50 of 50 cases plus the token check, in both environments |
| **Cluster scan** | kubescape v4.0.21 from the laptop (the release's binary, its SHA-256 checked; nothing installed in the cluster; `--keep-local`, nothing uploaded), frameworks NSA and MITRE ATT&CK, on staging and prod. Two findings fixed: the services now state their user (C-0013) and run with a read-only root filesystem and a small writable `/tmp` (C-0017); the rest explained below | ✅ Done 2026-11-29 |
| **Backups and a restore drill** | `make k8s-backup env=…`: a `pg_dump` of Postgres and a flushed `nodetool snapshot` of every application keyspace, copied off the node into the private folder with SHA-256 sums. `make k8s-restore-drill env=…`: the dump restored onto a fresh, throwaway Postgres server (a pod of the same image) and compared table by table; the event store's snapshot loaded with `nodetool import` into a scratch keyspace and compared partition by partition with live. Never over live data | ✅ Done 2026-11-29: staging drill all passed (316 s), prod backed up |

### Egress in detail

```mermaid
flowchart LR
    S["A service's pod"] -->|"53"| DNS["CoreDNS (kube-system)"]
    S -->|"own port"| P["Components it calls<br/>(same namespace)"]
    A["sre-agent"] -->|"9090 / 3100"| O["Prometheus, Loki"]
    A -->|"8080"| AR["Argo CD server"]
    A -->|"443, public addresses"| I["OpenRouter, GitHub"]
    A -->|"6443"| K["API server"]
    C["chaos-service"] -->|"6443"| K
    S -. "everything else: refused" .-> X["the internet, other<br/>namespaces, the API"]
```

- **Two things a plain NetworkPolicy can't do,** so the rules are wider than the intent, and the reason is written
  next to each. It matches addresses, not domain names, so the agent may reach *any* public address on 443, not only
  OpenRouter and GitHub; the OpenRouter key (with its credit limit) and the GitHub App's narrow permissions are what
  limit what it can do there. And the API server's address is the kind node's, which can change when Docker
  restarts, so the agent and chaos-service may reach port 6443 on any address; in this cluster only the API server
  listens there.
- **Order of rollout:** each component's own policy (which includes DNS) first, then the namespace's default deny,
  so no pod is ever cut off mid-change. Staging first; prod after its checks and the short demo passed.
- **How we know kindnet matches what we wrote:** a throwaway namespace showed that kindnet evaluates egress after
  a Service's address translation (the API server through `kubernetes.default` is reached with a rule on its
  endpoint's port), and that a rule for public addresses on 443 opens OpenRouter and GitHub but not port 80 or any
  in-cluster address.

### Pod Security in detail

- **What already passed:** all nine services, the web app and the smoke tests met `restricted` before this step
  (the chart set non-root users, no privilege escalation, dropped capabilities and the seccomp profile since
  Phase 5). A server-side dry run of the namespace label named the only violators: the three data stores and their
  two init jobs.
- **The data stores needed no data change:** their entrypoints already switched to their own user after starting as
  root, and their data was always owned by it (Postgres's data directory owned by 999 with mode 0700, as Postgres
  requires). They now start as that user. Each restarted once, staging first.
- **Proven:** every workload passed a server-side dry run into an enforcing namespace (23 workloads, 0 warnings); a
  root pod with no security settings is refused in both namespaces with the exact reasons; every smoke test passed
  after the restarts; on staging, the short demo passed under enforcement (259 s), so the agent's restarts and
  scale-ups create pods that are admitted.
- **Found on the way:** the first demo run after the data stores restarted failed. The agent's evidence reads the
  last 15 minutes of error logs, which were full of Redpanda's "connection refused" from that restart; the model
  concluded the memory leak came from the data stores and rightly declined to act on them. Rerun after those errors
  had left the window, it passed. Hence the runbook's rule: no data-store restart within 15 minutes of a chaos run.

### The cluster scan in detail

| Control | What it flagged | Fixed or why not |
|---|---|---|
| C-0013 Non-root containers | All nine services | **Fixed.** They always ran as non-root, but the user came only from the image; the pod now states it (`runAsUser` 10001, web 101), so a later image can't quietly change it |
| C-0017 Immutable container filesystem | Every workload | **Fixed for the eight Python services:** `readOnlyRootFilesystem` with a 64 MiB `emptyDir` on `/tmp` (no service writes to disk while running; the leak hook uses anonymous memory). **Kept writable:** web (its entrypoint writes `/config.js`, the QR code's address) and the data stores and their init jobs (they write their configuration at start, then their data) |
| C-0012 Credentials in configuration files | Five ConfigMaps | **False positive.** It matches the word "KEY" in `CASSANDRA_KEYSPACE`, and the init script's *references* to password variables; every value is in a SealedSecret |
| C-0034, C-0053 Service-account tokens | sre-agent, chaos-service | **Needed:** they call the Kubernetes API. The RBAC audit proves how little their tokens allow; no other pod mounts one |
| C-0002, C-0007, C-0015, C-0031, C-0035, C-0037 | `system:masters`, `kubeadm:cluster-admins`, the controller manager and the scheduler | **Kubernetes' own administrators and control plane,** not our workloads; on kind, the laptop's kubeconfig is the cluster admin. A shared cluster would give people narrower roles |

**Staging and prod after the fixes:** 159 resources passed and 34 failed (score 82), every failure in the
"explained" rows above. Both fixes went to staging first; the short demo passed there with read-only services (237 s)
before prod got them.

**The platform namespaces** (kube-system, argocd, observability, traefik, local-path-storage), scanned for the record:
124 passed, 99 failed (score 69). Nearly all are pods we don't build: kind's control plane, its CNI and kube-proxy
(host network, host paths, privileged by necessity), Grafana Alloy (host paths to read logs), Argo CD and the
monitoring charts (service-account tokens they use, no CPU limits on some), and Kubernetes' own controllers' roles.
Three point at the cluster itself: **C-0066 etcd encryption** (the next step of this ADR), **C-0067 audit logs**
(not configured: a known limitation) and **C-0068 PodSecurityPolicy** (an obsolete control: PSP was removed in
Kubernetes 1.25, replaced by Pod Security Admission, which this ADR enforces).

### Backups in detail

- **What is backed up:** Postgres `portfolio` (accounts, holdings, reservations, settlements: the money) and the
  Cassandra keyspaces `matching_engine` (the event store: the market's source of truth), `order_service`,
  `market_data` and `sre_agent`. Redpanda is not: its topics hold seven days of messages that the stores have already
  applied (and a data reset recreates them anyway).
- **Measured on staging (2026-11-29):** the backup takes about 50 s (a 66 MB dump, a 627 MB snapshot archive). The
  drill restored the dump onto a fresh Postgres in 5.5 s with all 8 tables identical to the dump (about 1.65 million
  rows), and loaded the event store's 6 tables into a scratch keyspace in 12 s, every (ticker, day) partition's
  event count and last sequence equal to live (884,801 events) and all 370 book snapshots equal.
- **Found on the way:** the first drill restored into a scratch database *inside* the live Postgres container; the
  restore pushed that container past its 256 MiB limit and the live Postgres restarted (it recovered by itself, no
  data lost). The restore now runs on a separate, throwaway Postgres pod. Cassandra's import stays in the live node
  (into a scratch keyspace): its peak memory during the backup was 1,288 of 2,048 MiB, and a throwaway Cassandra
  would not fit beside both environments in the laptop's memory.
- **Restoring over live data** wipes what is there, so it is a person's job; the steps are in the runbook.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Egress by domain name (Cilium FQDN policies, Calico enterprise, an egress proxy) | Needs another CNI or a proxy on one laptop, the same memory problem ADR-0018 avoided; the remaining risk is bounded by the agent's credentials |
| Allow egress to the whole namespace, rely on ingress policies | Simpler, but a pod could still reach anything outside its namespace; the point is to deny by default |
| A service mesh for mTLS and per-request policy | Out of scope by design (overview §5) |
| Enforce `restricted` Pod Security at once | Would refuse pods the moment it was labelled (the data stores set no securityContext): `warn` and `audit` first |
| Encrypt etcd on the live cluster without a test | The API server must restart with the configuration; a mistake there stops the cluster. A throwaway cluster first |

## Consequences

**Positive:** a pod that asks for root, privilege escalation or extra capabilities is refused in both application
namespaces, so a bad manifest can't quietly weaken them; a compromised service can't call out to the internet or the
API server; the agent's reach is written
down and checked (`make k8s-check c=netpol`: 16 incoming and 14 outgoing cases); each step is reversible
(`global.egressPolicies: false`, `deny_egress_environments`).

**Negative:** a new outgoing connection now needs a line in values, or it fails (by design; the check catches it);
the internet and API-server rules are broader than their intent, for the reasons above.

## Common questions

**Q: Why deny outgoing traffic if incoming traffic is already denied?**
A: Ingress rules protect the destination; egress rules limit what a compromised source can do. With only ingress
denied, a broken service could still reach the internet or the API server. Default-deny both ways is the usual
baseline for least privilege on the network.

**Q: The agent can reach any address on 443. Isn't that the same as no rule?**
A: No: it can't reach port 80, any other port, other namespaces, or other services' data stores. Filtering by name
needs a different CNI or a proxy; what the agent can do on the internet is limited by its credentials instead.

**Q: How did you roll it out without breaking anything?**
A: Each pod's own policy first, which includes DNS, then the namespace's default deny; staging first, with 30
connection checks and the short demo, then prod with the same checks.
