# 09 — Measuring progress

> How we know whether the move to microservices is working, measured from what really happened: Git history, the
> releases, and the SRE agent's incident records. The metrics and their targets were set in Phase 0
> ([roadmap, "Measuring progress"](07-roadmap.md#measuring-progress)). The four delivery metrics come from Forsgren,
> Humble and Kim, *Accelerate* (2018), the DORA research programme.

**Regenerate:** `python3 scripts/dora_report.py --incidents-env staging` prints the tables below and writes the raw
numbers to `build/metrics/dora.json`. Where a metric can't be computed honestly from this history, this page says
so instead of estimating it.

## The numbers (generated 2026-11-28 from `main` at `84369be`)

| Metric | Prod | Notes |
|---|---|---|
| Releases (merges that changed prod image tags) | 4: #9 (2026-11-24, 9 services), #12 (2026-11-24, 9 services), #28 (2026-11-28, 9 services), #31 (2026-11-28, 2 services) | 29 service deployments; 4.8 days between the first and the last. #9 was the first GitOps deploy of prod |
| Lead time, code on `main` → prod release merge (hours) | median 5.29, range 0.24–68.66 (n = 20) | Includes the wait for a person to promote and merge; Argo CD then syncs in about a minute. #9 has none: its code came in the same merge |
| Change failure rate | 0 reverts of 4 releases | A prod incident within 1 h is the other half of the definition; the agent has watched prod only since #28 |
| Independent deploy ratio (one service per release) | 0 of 4 | 3 promoted all nine services; #31 promoted two (portfolio-service and web, one feature) |

| Metric | Staging | Notes |
|---|---|---|
| Image or settings changes reaching `main` | 68 commits | Per day: 2026-11-23 1, 2026-11-24 9, 2026-11-25 27, 2026-11-26 11, 2026-11-27 14, 2026-11-28 6 |
| Reverts | 4, all deliberate tests | Two bad releases for the Git rehearsal, two GitOps checks |
| Agent incidents (as stored, since the data reset of 2026-11-28 01:34 IST) | 13: RECOVERED 8, ESCALATED 4, AUTO_CLEARED 1 | The 4 escalations are the designed database decline (`OrderServiceCircuitOpen` is information-only) |
| Time to restore, RECOVERED after an action (s) | median 28.5, range 19–87 (n = 8) | Alert fired → alert cleared after the agent's fix |

| Architecture metric | Result | Notes |
|---|---|---|
| Pull requests touching more than one service folder | 12 of 26 (46%) | By services touched: 0 → 12, 1 → 2, 2 → 2, 3 → 1, 4 → 2, 7 → 2, 8 → 1, 9 → 4 |

## What each number means

| Metric (target from Phase 0) | Result | Reading |
|---|---|---|
| **Deployment frequency** (≥ 5 a week across services) | 29 service deployments to prod in 4.8 days, in 4 releases | The count meets the target; the shape mostly doesn't. Three releases promoted all nine services, because prod was held back on purpose while chaos and the agent were built and tested on staging (owner's decision). #31 shipped one feature's two services alone |
| **Lead time for changes** (< 30 minutes, excluding the approval wait) | Median 5.29 h, 0.24–68.66 h, *including* the wait | With one person approving, the wait can't be separated from the pipeline in Git's record. #31 shows the pipeline without a long wait: 14 minutes from the merge to `main` to the prod release merge, including CI's 10-minute run and the staging check. Argo CD then synced prod in 20 s (#31), 72 s (#12) and 75 s (#28). The 66–69-hour cases are images that waited for the Phase 8 promotion by decision |
| **Change failure rate** (< 15%) | 0 of 4 prod releases; 0 unplanned reverts on staging | True but thin: four releases is too few to show a rate. Problems were caught on staging before merging, which is the point of staging; [SRE agent design §11](03-architecture/05-sre-agent-design.md#11-measured-on-staging) lists them |
| **Time to restore** (< 3 minutes for the scenarios the agent fixes) | 19–87 s on staging (median 28.5 s, n = 8); the scenario table in §11 gives 23–45 s | Met, on staging. Prod has had no incident yet. The slowest, 87 s, was a panic sell in the first short demo after the data reset |
| **Incidents auto-remediated** (≥ 90% of chaos runs) | 8 of 8 remediable incidents recovered after the agent's action | Met. The 4 escalations were the designed decline, which is the right answer |
| **Mean time to detect** (< 90 s) | Alert fired → incident opened: 1–5 s ([§11](03-architecture/05-sre-agent-design.md#11-measured-on-staging)) | The experiment-start → incident time depends on the scenario (the leak takes minutes to cross 70% by design). chaos-service keeps experiments in memory, so their history lasts only as long as its pod; the per-scenario times are in [chaos scenarios §5](03-architecture/06-chaos-scenarios.md#5-alert-rules-prometheus-used-by-the-agent) |
| **Independent deploy ratio** (> 80%) | 0 of 4 prod releases changed exactly one service | Missed. #31 left the other seven services untouched, but it changed two, so by the definition it doesn't count. Nothing stops a one-service release: `make promote s=<service>` promotes one, and each service has its own Argo CD Application |
| **Cross-service change ratio** (< 20% of PRs) | 46% | Missed. Mostly phase-sized pull requests (a phase changed several services at once) and changes to the shared `runtime/`, which is copied into all eight services. [Service sizing §6](02-domain/03-service-sizing.md#6-re-sizing-revisited-phase-8-after-building-it) says what we would change |
| **Contract breakages** (0 found in staging) | Not computable honestly | CI runs the contract tests on every pull request, but its history doesn't record which failures were contract failures, and staging problems aren't tagged by cause. We would need to label them from now on |
| **Shared-data violations** (0) | 0 | Each service logs in with its own role, which can reach only its own keyspace or database; tested since Phase 1 ([data ownership](03-architecture/02-data-ownership.md)) |

## Common questions

**Q: Why not report "lead time under 30 minutes" when the pipeline itself takes about a minute?**
A: Because the target excludes the approval wait and our records can't. A promotion pull request's merge time is
when one person decided to release, so it holds the waiting time too. We report what Git recorded, and the measured
pipeline time beside it.

**Q: Isn't a 0% change failure rate suspicious?**
A: With four releases it says little, and this page says so. What it does show is that the gates worked: problems
were found on staging (several are listed in the SRE agent design) and fixed before any release.

**Q: Two architecture metrics missed their targets. What does that tell you?**
A: That the service boundaries hold at run time, but the development process is still coupled in two places:
batched releases (a choice, easy to change) and the copied runtime (a design trade-off). Publishing the runtime as a
versioned package is the next step on the "decreasing coordination" trajectory.

**Q: Where does the agent's time to restore come from?**
A: From the incidents the agent stores itself (`GET /v1/incidents`): each records when the alert fired and when it
cleared after the action. The script reads them through the gateway as the presenter.
