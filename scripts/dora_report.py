#!/usr/bin/env python3
"""Measure the move to microservices from real history: the DORA four and the architecture metrics.

    python3 scripts/dora_report.py [--incidents-env staging] [--json build/metrics/dora.json]

Reads only what was really recorded:

- Git (`main`'s first-parent history): prod releases are merges that changed an image tag in
  `deploy/envs/prod/<service>.yaml`; staging changes are commits that changed a tag in
  `deploy/envs/staging/`; reverts are commits whose message starts with `Revert "`.
- GitHub (`gh`): nothing beyond Git is needed; pull request numbers come from merge messages.
- The SRE agent's incident API (optional, `--incidents-env`): time to restore, as each incident
  recorded it (alert fired → alert cleared after the agent's action).

Prints Markdown tables (docs/09-measuring-progress.md quotes them) and writes the raw numbers as
JSON. Where a metric cannot be computed honestly from this history, it says so instead of guessing.
Standard library only (system python3 is enough).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r'^\+\s*tag:\s*"?([0-9a-f]{7,40})"?', re.M)
SERVICES = [
    "api-gateway",
    "order-service",
    "matching-engine",
    "market-data-service",
    "portfolio-service",
    "bot-traders",
    "sre-agent",
    "chaos-service",
    "web",
]
DELIBERATE = re.compile(
    r"deliberately bad|GitOps check", re.I
)  # tests that broke things on purpose


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def when(commit: str) -> datetime:
    return datetime.fromisoformat(git("show", "-s", "--format=%cI", commit).strip())


@dataclass
class Release:
    """A merge on main that changed at least one prod image tag."""

    merge: str
    pr: str
    at: str
    services: dict[str, str]  # service -> new tag
    lead_time_hours: dict[str, float] = field(
        default_factory=dict
    )  # main merge of the code -> release


def first_parent_merges(path: str) -> list[str]:
    out = git("log", "--first-parent", "main", "--format=%H", "--", path)
    return list(reversed(out.split()))


def tag_changes(commit: str, env: str) -> dict[str, str]:
    changed = {}
    for service in SERVICES:
        diff = git("diff", f"{commit}^1", commit, "--", f"deploy/envs/{env}/{service}.yaml")
        m = TAG.search(diff)
        if m:
            changed[service] = m.group(1)
    return changed


def landed_on_main(sha: str) -> str | None:
    """The first-parent commit of main that first contained `sha` (its PR's merge)."""
    try:
        full = git("rev-parse", f"{sha}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        return None
    line = list(reversed(git("rev-list", "--first-parent", "main").split()))  # oldest first
    if full in line:
        return full  # built from main itself (CI builds each merge commit)

    def contains(commit: str) -> bool:
        is_ancestor = ["git", "merge-base", "--is-ancestor", full, commit]
        return subprocess.run(is_ancestor, cwd=ROOT, check=False).returncode == 0

    # Once a commit of main's first-parent line contains `full`, every later one does too, so
    # the PR merge that brought it in is the first one that does: a binary search finds it.
    lo, hi = 0, len(line) - 1
    if not contains(line[hi]):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if contains(line[mid]):
            hi = mid
        else:
            lo = mid + 1
    return line[lo]


def pr_number(merge: str) -> str:
    m = re.search(r"Merge pull request #(\d+)", git("show", "-s", "--format=%s", merge))
    return f"#{m.group(1)}" if m else merge[:7]


def prod_releases() -> list[Release]:
    releases = []
    for commit in first_parent_merges("deploy/envs/prod"):
        changed = tag_changes(commit, "prod")
        if not changed:
            continue  # a settings or sealed-secret change, not a release of an image
        at = when(commit)
        release = Release(commit[:7], pr_number(commit), at.isoformat(), changed)
        for service, tag in changed.items():
            source = landed_on_main(tag)
            if source and source != commit:  # same merge: code and its first deploy together
                release.lead_time_hours[service] = round(
                    (at - when(source)).total_seconds() / 3600, 2
                )
        releases.append(release)
    return releases


def staging_changes() -> list[dict[str, str]]:
    """Every commit (on any branch that reached main) that changed a staging image tag."""
    out = []
    for line in git("log", "main", "--format=%H|%cI|%s", "--", "deploy/envs/staging").splitlines():
        sha, at, subject = line.split("|", 2)
        if git("show", "-s", "--format=%P", sha).count(" "):
            continue  # a merge: its changes are the commits below it
        changed = tag_changes(sha, "staging")
        if changed:
            out.append(
                {"commit": sha[:7], "at": at, "subject": subject, "services": ",".join(changed)}
            )
    return out


def reverts() -> list[dict[str, str]]:
    out = []
    for line in git(
        "log", "main", "--no-merges", "--format=%H|%cI|%s", '--grep=^Revert "'
    ).splitlines():
        sha, at, subject = line.split("|", 2)
        out.append(
            {
                "commit": sha[:7],
                "at": at,
                "subject": subject,
                "deliberate": bool(DELIBERATE.search(subject)),
            }
        )
    return out


def cross_service_changes() -> dict[str, object]:
    """Merged pull requests by how many service folders they touched.

    The roadmap's target: under 20% touch more than one.
    """
    counts: Counter[int] = Counter()
    for line in git("log", "--first-parent", "main", "--merges", "--format=%H|%s").splitlines():
        sha, subject = line.split("|", 1)
        if not subject.startswith("Merge pull request"):
            continue
        files = git("diff", "--name-only", f"{sha}^1", sha).split()
        touched = {f.split("/")[1] for f in files if f.startswith("services/")} | (
            {"web"} if any(f.startswith("web/") for f in files) else set()
        )
        counts[len(touched)] += 1
    total = sum(counts.values())
    many = sum(v for k, v in counts.items() if k > 1)
    return {
        "pull_requests": total,
        "by_services_touched": dict(sorted(counts.items())),
        "more_than_one": many,
    }


def incidents(env: str) -> list[dict[str, object]]:
    """The agent's incidents in one environment (Q-17), through the gateway, as the presenter."""
    sys.path.insert(0, str(ROOT / "scripts"))
    passcode = subprocess.run(
        [sys.executable, "scripts/k8s.py", "secret", "--env", env, "admin-passcode"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    base = "http://localhost:8090" if env == "staging" else "http://localhost"

    def call(method: str, path: str, body: object = None, token: str | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(base + path, method=method, data=data, headers=headers)  # noqa: S310
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (the local ingress, http)
            return json.load(r)

    token = call("POST", "/v1/admin/sessions", {"nickname": "presenter", "passcode": passcode})[
        "access_token"
    ]
    return call("GET", "/v1/incidents?limit=100", token=token)["items"]


def describe(values: list[float]) -> str:
    if not values:
        return "none"
    if len(values) == 1:
        return f"{values[0]:g}"
    middle = statistics.median(values)
    return f"median {middle:g}, range {min(values):g}–{max(values):g} (n = {len(values)})"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--incidents-env", choices=["staging", "prod"], help="also read the agent's incidents"
    )
    ap.add_argument("--json", default="build/metrics/dora.json")
    args = ap.parse_args()

    head = git("rev-parse", "--short", "main").strip()
    rel = prod_releases()
    stg = staging_changes()
    rev = reverts()
    xs = cross_service_changes()
    inc = incidents(args.incidents_env) if args.incidents_env else []

    first, last = (
        (datetime.fromisoformat(rel[0].at), datetime.fromisoformat(rel[-1].at))
        if rel
        else (None, None)
    )
    leads = [h for r in rel for h in r.lead_time_hours.values()]
    single = sum(1 for r in rel if len(r.services) == 1)
    staging_days = Counter(c["at"][:10] for c in stg)
    unplanned = [r for r in rev if not r["deliberate"]]
    prod_reverts = [r for r in rev if "prod" in r["subject"]]
    recovered = [
        i
        for i in inc
        if i.get("resolution") == "RECOVERED" and i.get("time_to_recover_seconds") is not None
    ]
    ttr = [float(i["time_to_recover_seconds"]) for i in recovered]

    def row(*cells: object) -> None:
        print("| " + " | ".join(str(c) for c in cells) + " |")

    def table(*head: str) -> None:
        print()
        row(*head)
        row(*["---"] * len(head))

    generated = f"{datetime.now().astimezone():%Y-%m-%d %H:%M %Z}"
    print(f"## Generated {generated} from main at `{head}`")

    table("Metric", "Prod", "Notes")
    listed = ", ".join(f"{r.pr} ({r.at[:10]}, {len(r.services)} services)" for r in rel)
    span = ""
    if first and last and last > first:
        span = f"; {(last - first) / timedelta(days=1):.1f} days between the first and the last"
    deployments = sum(len(r.services) for r in rel)
    row(
        "Releases (promotion merges)",
        f"{len(rel)}: {listed}",
        f"{deployments} service deployments{span}",
    )
    row(
        "Lead time, code on `main` → prod release merge (hours)",
        describe(leads),
        "Includes the wait for a person to promote and merge; Argo CD then syncs in about a minute."
        " A release whose code came in the same merge (the first GitOps deploy) has none",
    )
    row(
        "Change failure rate",
        f"{len(prod_reverts)} reverts of {len(rel)} releases",
        "A prod incident within 1 h is the other half of the definition: see the incidents line",
    )
    partial = [r for r in rel if 1 < len(r.services) < len(SERVICES)]
    whole = sum(1 for r in rel if len(r.services) == len(SERVICES))
    note = f"{whole} promoted all nine services"
    if partial:
        named = "; ".join(f"{r.pr}: {', '.join(sorted(r.services))}" for r in partial)
        note += f"; {len(partial)} promoted a subset ({named})"
    row("Independent deploy ratio (one service per release)", f"{single} of {len(rel)}", note)

    table("Metric", "Staging", "Notes")
    per_day = ", ".join(f"{d} {n}" for d, n in sorted(staging_days.items()))
    row("Image or settings changes reaching `main`", f"{len(stg)} commits", f"Per day: {per_day}")
    planned = len(rev) - len(unplanned)
    subjects = "; ".join(str(r["subject"])[:70] for r in rev)
    row("Reverts", f"{len(rev)} ({planned} deliberate tests, {len(unplanned)} unplanned)", subjects)
    if args.incidents_env:
        res = Counter(str(i.get("resolution")) for i in inc)
        outcomes = ", ".join(f"{k} {v}" for k, v in sorted(res.items()))
        row(
            f"Agent incidents ({args.incidents_env}, as stored now)",
            f"{len(inc)}: {outcomes}",
            "The history starts at the last data reset",
        )
        row(
            "Time to restore, RECOVERED after an action (s)",
            describe(ttr),
            "Alert fired → alert cleared after the agent's fix",
        )

    table("Architecture metric", "Result", "Notes")
    total = int(xs["pull_requests"])  # type: ignore[call-overload]
    many = int(xs["more_than_one"])  # type: ignore[call-overload]
    pct = 100 * many / total if total else 0
    row(
        "Pull requests touching more than one service folder",
        f"{many} of {total} ({pct:.0f}%)",
        f"By services touched: {xs['by_services_touched']}",
    )

    out = ROOT / args.json
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "generated_from": head,
                "prod_releases": [asdict(r) for r in rel],
                "staging_changes": stg,
                "reverts": rev,
                "cross_service": xs,
                "incidents": inc,
            },
            indent=1,
        )
    )
    print(f"\n(raw numbers: {args.json})", file=sys.stderr)


if __name__ == "__main__":
    main()
