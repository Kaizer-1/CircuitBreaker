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
| **Pod Security Admission** | Label namespaces `warn` and `audit` first to list violations; harden the securityContexts (the data stores included); then `enforce: restricted` on staging, the short demo, then prod; platform namespaces `baseline` or a written reason | In progress |
| **etcd encryption at rest** | An `EncryptionConfiguration` for Secrets on the API server; proven on a throwaway kind cluster first (a Secret read straight from etcd: plaintext before, `k8s:enc:` after), then applied to the real cluster through a rebuild the owner runs. The encryption key is a bootstrap secret: never in Git, created reproducibly by `make platform`, backed up in the private folder like the sealing key, with a restore note in the runbook | In progress |
| **RBAC audit** | A `kubectl auth can-i --as=system:serviceaccount:…` matrix for every ServiceAccount, kept as a check | In progress |
| **Cluster scan** | kubescape from the laptop (a pinned binary; nothing installed in the cluster); each finding fixed or explained | In progress |
| **Backups and a restore drill** | `pg_dump` and `nodetool snapshot` copied off the node; restored into a scratch database and keyspace (never over live data) and compared | In progress |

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

## Alternatives considered

| Alternative | Why not |
|---|---|
| Egress by domain name (Cilium FQDN policies, Calico enterprise, an egress proxy) | Needs another CNI or a proxy on one laptop, the same memory problem ADR-0018 avoided; the remaining risk is bounded by the agent's credentials |
| Allow egress to the whole namespace, rely on ingress policies | Simpler, but a pod could still reach anything outside its namespace; the point is to deny by default |
| A service mesh for mTLS and per-request policy | Out of scope by design (overview §5) |
| Enforce `restricted` Pod Security at once | Would refuse pods the moment it was labelled (the data stores set no securityContext): `warn` and `audit` first |
| Encrypt etcd on the live cluster without a test | The API server must restart with the configuration; a mistake there stops the cluster. A throwaway cluster first |

## Consequences

**Positive:** a compromised service can't call out to the internet or the API server; the agent's reach is written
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
