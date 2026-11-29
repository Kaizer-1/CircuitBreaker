#!/usr/bin/env python3
"""Back up an environment's data stores, and prove the backup restores (Phase 8, ADR-0022).

    python3 scripts/backup.py backup --env staging     # make k8s-backup env=staging
    python3 scripts/backup.py drill  --env staging     # make k8s-restore-drill env=staging

backup: Postgres `portfolio` as a pg_dump (custom format) and a Cassandra snapshot of every
application keyspace (flushed first), copied off the node into private/backups/<env>/<UTC time>/
(git-ignored), with a manifest of SHA-256 sums. The snapshot is cleared on the node once copied.

drill: stops the environment's bots (so nothing changes while it compares), takes a backup, then
restores it into SCRATCH copies, never over live data:
- Postgres: pg_restore onto a fresh, throwaway Postgres server (a pod of the same image, deleted
  afterwards; the restore never runs in the live database's container); every table's data is
  compared with the dump's own (row counts and a hash of the sorted rows), so the check doesn't
  depend on live traffic.
- Cassandra: the archive is unpacked into the pod and its matching_engine files loaded with
  `nodetool import` into a new keyspace `drill_matching_engine` (the event store, the market's
  source of truth); every (ticker, day) partition's event count and last sequence, and every
  snapshot hour's count, are compared with live.
Both scratch copies are dropped afterwards and the bots are put back as they were. Nothing here
deletes or overwrites live data, so a script may run it (data-wiping commands are a person's).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k8s  # noqa: E402
import k8s_checks as checks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEYSPACES = ["matching_engine", "order_service", "market_data", "sre_agent"]
DATA = "/var/lib/cassandra/data"
DRILL_DIR = "/var/lib/cassandra/drill"
SCRATCH_PG = "restore-drill-postgres"
KUBECTL = ["kubectl", "--context", "kind-circuitbreaker"]


def exec_bytes(env: str, pod: str, *command: str, stdin: bytes | None = None) -> bytes:
    interactive = ["-i"] if stdin is not None else []
    out = subprocess.run(  # noqa: S603 (fixed command)
        [*KUBECTL, "exec", *interactive, "-n", env, pod, "--", *command],
        input=stdin,
        capture_output=True,
    )
    if out.returncode != 0:
        sys.exit(f"{pod}: {' '.join(command[:3])} failed: {out.stderr.decode()[-400:]}")
    return out.stdout


def text(env: str, pod: str, *command: str, stdin: bytes | None = None) -> str:
    return exec_bytes(env, pod, *command, stdin=stdin).decode()


def cql(env: str, statement: str) -> str:
    admin = k8s.secret_value(env, "cassandra-admin", "password")
    return text(env, "cassandra-0", "cqlsh", "-u", "cassandra", "-p", admin, "-e", statement)


def cql_json(env: str, statement: str) -> list[dict]:
    """SELECT JSON …: one dict per row."""
    out = cql(env, f"PAGING OFF; {statement}")
    return [json.loads(line) for line in map(str.strip, out.splitlines()) if line.startswith("{")]


SAFE = re.compile(r"^[A-Z]{1,8}$|^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2}(\.\d+)?Z?)?$")


def where(**key: str) -> str:
    """A WHERE clause from values read back from our own tables, checked against their formats
    (tickers, dates, timestamps) before they go into the statement."""
    for value in key.values():
        if not SAFE.match(value):
            sys.exit(f"unexpected key value {value!r}")
    return " AND ".join(f"{k} = '{v}'" for k, v in key.items())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- backup


def backup(env: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "private" / "backups" / env / stamp
    out.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    checks.heading(f"Back up {env}'s data stores → {out.relative_to(ROOT)}")

    dump = exec_bytes(env, "postgres-0", "pg_dump", "-U", "postgres", "-Fc", "portfolio")
    (out / "portfolio.dump").write_bytes(dump)
    print(f"  Postgres portfolio: pg_dump, {len(dump) / 1e6:.1f} MB")

    tag = f"backup-{stamp}"
    for keyspace in KEYSPACES:
        text(env, "cassandra-0", "nodetool", "flush", keyspace)
    text(env, "cassandra-0", "nodetool", "snapshot", "-t", tag, *KEYSPACES)
    find = f"find {' '.join(KEYSPACES)} -type d -path '*/snapshots/{tag}'"
    archive = exec_bytes(env, "cassandra-0", "sh", "-c", f"cd {DATA} && {find} | tar czf - -T -")
    (out / "cassandra.tar.gz").write_bytes(archive)
    text(env, "cassandra-0", "nodetool", "clearsnapshot", "-t", tag, "--", *KEYSPACES)
    size = len(archive) / 1e6
    print(
        f"  Cassandra {', '.join(KEYSPACES)}: snapshot {tag}, {size:.1f} MB (cleared on the node)"
    )

    files = {
        p.name: {"bytes": p.stat().st_size, "sha256": sha256(p)} for p in sorted(out.iterdir())
    }
    seconds = round(time.monotonic() - began, 1)
    manifest = {"environment": env, "taken_at": stamp, "snapshot_tag": tag, "files": files}
    (out / "manifest.json").write_text(json.dumps({**manifest, "seconds": seconds}, indent=2))
    checks.verdict(True, f"backup written in {seconds} s")
    return out


# --------------------------------------------------------------------------- Postgres drill


def copy_rows(plain_sql: str) -> dict[str, tuple[int, str]]:
    """Each table's COPY block from a plain dump: (rows, hash of the sorted rows)."""
    tables: dict[str, tuple[int, str]] = {}
    for m in re.finditer(r"^COPY (\S+) .*? FROM stdin;\n(.*?)^\\\.$", plain_sql, re.M | re.S):
        rows = sorted(r for r in m.group(2).split("\n") if r)
        tables[m.group(1)] = (len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16])
    return tables


def scratch_postgres_pod(env: str) -> dict:
    """A throwaway Postgres server, the same image as the live one, to restore into: the restore
    never runs inside the live database's container (it once did, and the live Postgres hit its
    256 MiB limit and restarted). Pod Security "restricted", no network at all (the namespace
    denies egress and no policy lets anything in), its data on an emptyDir that goes with it."""
    values = (ROOT / "charts/circuitbreaker/charts/postgres/values.yaml").read_text()
    image = re.search(r"^image:\s*(\S+)", values, re.M).group(1)  # type: ignore[union-attr]
    restricted = {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}
    pod_security = {
        "runAsNonRoot": True,
        "runAsUser": 999,
        "runAsGroup": 999,
        "fsGroup": 999,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    container = {
        "name": "postgres",
        "image": image,
        "securityContext": restricted,
        "env": [
            {"name": "POSTGRES_PASSWORD", "value": secrets.token_hex(12)},  # never used: local
            {"name": "PGDATA", "value": "/var/lib/postgresql/data/pgdata"},
        ],
        "resources": {
            "requests": {"cpu": "100m", "memory": "128Mi"},
            "limits": {"cpu": "1", "memory": "512Mi"},
        },
        "volumeMounts": [
            {"name": "data", "mountPath": "/var/lib/postgresql/data"},
            {"name": "run", "mountPath": "/var/run/postgresql"},
        ],
    }
    labels = {"app.kubernetes.io/name": SCRATCH_PG, "app.kubernetes.io/part-of": "circuitbreaker"}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": SCRATCH_PG, "namespace": env, "labels": labels},
        "spec": {
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "securityContext": pod_security,
            "containers": [container],
            "volumes": [{"name": "data", "emptyDir": {}}, {"name": "run", "emptyDir": {}}],
        },
    }


def wait_for_postgres(env: str) -> None:
    """The image's entrypoint runs initdb, then restarts the server: wait for the second start."""
    checks.kubectl(
        "wait", "--for=condition=Ready", f"pod/{SCRATCH_PG}", "-n", env, "--timeout=120s"
    )
    for _ in range(60):
        ready = subprocess.run(  # noqa: S603 (fixed command)
            [*KUBECTL, "exec", "-n", env, SCRATCH_PG, "--", "pg_isready", "-U", "postgres"],
            capture_output=True,
        )
        if ready.returncode == 0:
            time.sleep(3)
            return
        time.sleep(2)
    sys.exit("the scratch Postgres never accepted connections")


def drill_postgres(env: str, backup_dir: Path) -> bool:
    checks.heading("Postgres: restore onto a fresh, throwaway server and compare with the dump")
    dump = (backup_dir / "portfolio.dump").read_bytes()
    checks.kubectl("delete", "pod", SCRATCH_PG, "-n", env, "--ignore-not-found", "--wait=true")
    checks.kubectl("apply", "-f", "-", input_text=json.dumps(scratch_postgres_pod(env)))
    try:
        wait_for_postgres(env)
        text(env, SCRATCH_PG, "psql", "-U", "postgres", "-At", "-c", "CREATE DATABASE portfolio")
        began = time.monotonic()
        restore = ["pg_restore", "-U", "postgres", "-d", "portfolio", "--no-owner", "--no-acl"]
        exec_bytes(env, SCRATCH_PG, *restore, stdin=dump)
        seconds = time.monotonic() - began
        dumped = text(env, SCRATCH_PG, "pg_restore", "--data-only", "-f", "-", stdin=dump)
        again = text(env, SCRATCH_PG, "pg_dump", "-U", "postgres", "--data-only", "portfolio")
    finally:
        checks.kubectl("delete", "pod", SCRATCH_PG, "-n", env, "--ignore-not-found", "--wait=false")
    from_dump, restored = copy_rows(dumped), copy_rows(again)
    ok = checks.verdict(bool(from_dump), f"restored in {seconds:.1f} s; {len(from_dump)} tables")
    for table, (rows, digest) in sorted(from_dump.items()):
        same = restored.get(table) == (rows, digest)
        ok &= checks.verdict(same, f"{table}: {rows} rows, same data")
    return ok


# --------------------------------------------------------------------------- Cassandra drill


def load_scratch(env: str, keyspace: str, scratch: str, tag: str) -> int:
    """Recreate every table of `keyspace` under `scratch` from its snapshot's schema.cql and load
    the snapshot's SSTables into it with nodetool import. Returns the number of tables."""
    tables = text(env, "cassandra-0", "sh", "-c", f"ls {DRILL_DIR}/{keyspace}").split()
    for table_dir in tables:
        table = table_dir.rsplit("-", 1)[0]
        snapshot = f"{DRILL_DIR}/{keyspace}/{table_dir}/snapshots/{tag}"
        schema = text(env, "cassandra-0", "cat", f"{snapshot}/schema.cql")
        schema = schema.replace(f"{keyspace}.", f"{scratch}.")
        schema = re.sub(r"\bID = [0-9a-f-]+\s*(AND\s+)?", "", schema)  # a new table, a new ID
        # One line, no trailing ";": cqlsh -e reads what follows the last ";" as another statement.
        cql(env, " ".join(schema.split()).rstrip(";"))
        text(env, "cassandra-0", "nodetool", "import", scratch, table, snapshot)
    return len(tables)


def same_in_both(env: str, select: str, keyspace: str, scratch: str, clause: str) -> list[dict]:
    """The same SELECT JSON in the live keyspace and the scratch copy; the live rows if equal."""
    live = cql_json(env, select.format(keyspace) + f" WHERE {clause}")
    copy = cql_json(env, select.format(scratch) + f" WHERE {clause}")
    return live if live == copy else []


def drill_cassandra(env: str, backup_dir: Path) -> bool:
    checks.heading("Cassandra: load the event store's backup into a scratch keyspace, compare")
    keyspace, scratch = "matching_engine", "drill_matching_engine"
    archive = (backup_dir / "cassandra.tar.gz").read_bytes()
    tag = json.loads((backup_dir / "manifest.json").read_text())["snapshot_tag"]
    text(env, "cassandra-0", "sh", "-c", f"rm -rf {DRILL_DIR} && mkdir -p {DRILL_DIR}")
    exec_bytes(env, "cassandra-0", "tar", "xzf", "-", "-C", DRILL_DIR, stdin=archive)
    replication = "{'class': 'SimpleStrategy', 'replication_factor': 1}"
    cql(env, f"DROP KEYSPACE IF EXISTS {scratch}")
    cql(env, f"CREATE KEYSPACE {scratch} WITH replication = {replication}")
    try:
        began = time.monotonic()
        count = load_scratch(env, keyspace, scratch, tag)
        took = time.monotonic() - began
        ok = checks.verdict(
            count > 0, f"loaded {count} tables with nodetool import in {took:.1f} s"
        )

        listing = "SELECT JSON ticker, day FROM {}.ticker_days"
        days = cql_json(env, listing.format(keyspace))
        same = sorted(map(json.dumps, days)) == sorted(
            map(json.dumps, cql_json(env, listing.format(scratch)))
        )
        ok &= checks.verdict(same, f"ticker_days: the same {len(days)} (ticker, day) partitions")
        events = 0
        counted = "SELECT JSON count(*) AS n, max(sequence) AS last FROM {}.market_events"
        for d in days:
            clause = where(ticker=d["ticker"], day=d["day"])
            rows = same_in_both(env, counted, keyspace, scratch, clause)
            events += rows[0]["n"] if rows else 0
            what = f"{rows[0]['n']} events, last sequence {rows[0]['last']}" if rows else "differs"
            ok &= checks.verdict(bool(rows), f"market_events {d['ticker']} {d['day']}: {what}")
        print(f"  {events} events in all")

        listing = "SELECT JSON ticker, hour FROM {}.snapshot_hours"  # the keyspace is ours
        hours = cql_json(env, listing.format(keyspace))
        snaps, alike = 0, True
        counted = "SELECT JSON count(*) AS n FROM {}.book_snapshots_by_hour"
        for h in hours:
            clause = where(ticker=h["ticker"], hour=h["hour"])
            rows = same_in_both(env, counted, keyspace, scratch, clause)
            snaps += rows[0]["n"] if rows else 0
            alike &= bool(rows)
        what = f"{snaps} snapshots in {len(hours)} hours"
        ok &= checks.verdict(alike, f"book_snapshots_by_hour: {what}, all the same")
    finally:
        cql(env, f"DROP KEYSPACE IF EXISTS {scratch}")
        text(env, "cassandra-0", "sh", "-c", f"rm -rf {DRILL_DIR}")
    return ok


# --------------------------------------------------------------------------- main


def bots_running(env: str) -> bool:
    out = checks.kubectl(
        "get", "configmap", "operator-settings", "-n", env, "-o", "jsonpath={.data.BOTS_ENABLED}",
        check=False,
    )  # fmt: skip
    return out.strip() == "true"


def bots(env: str, on: bool) -> None:
    command = [sys.executable, "scripts/k8s.py", "bots", "--env", env, *([] if on else ["--stop"])]
    subprocess.run(command, cwd=ROOT, check=True)  # noqa: S603 (fixed command)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["backup", "drill"])
    ap.add_argument("--env", default="staging", choices=["staging", "prod"])
    args = ap.parse_args()
    if args.action == "backup":
        backup(args.env)
        return
    began = time.monotonic()
    were_on = bots_running(args.env)
    if were_on:
        bots(args.env, on=False)
        time.sleep(20)  # the last orders settle
    try:
        backup_dir = backup(args.env)
        ok = drill_postgres(args.env, backup_dir)
        ok &= drill_cassandra(args.env, backup_dir)
    finally:
        if were_on:
            bots(args.env, on=True)
    seconds = round(time.monotonic() - began)
    report = {"ok": ok, "seconds": seconds, "backup": str(backup_dir.relative_to(ROOT))}
    (backup_dir / "drill.json").write_text(json.dumps(report, indent=2))
    print(f"\n{'all passed' if ok else 'FAILED'} in {seconds} s")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
