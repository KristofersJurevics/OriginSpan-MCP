"""Disposable native PostgreSQL qualification on the one public Ubuntu CI job.

No caller-supplied database URL, real data, model, retained volume, artifact
upload or production access. All credentials and schemas are synthetic.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree as ET

import psycopg
from psycopg import sql
from sqlalchemy.engine import URL
from qualify_native_postgres_bootstrap import require_development_push

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ("pgvector/pgvector:0.8.7-pg16-bookworm@sha256:"
         "018b4a92e634c3a5715f613dd43497e3d8028ae051be7ba6fd127bcffb0e7957")
EXPECTED_PG = 160016
EXPECTED_VECTOR = "0.8.7"
TESTS = (
    "tests/test_native_schema.py", "tests/test_scoped_vectors.py",
    "tests/test_scoped_runtime.py", "tests/test_scoped_connection_profile.py",
)
REQUIRED_TESTS = (
    "test_operator_provisioning_idempotent_and_scope_constraints",
    "test_native_definition_drift_rejected_without_repair",
    "test_fenced_static_dml_scope_exact_ranking_and_old_snapshots",
    "test_restricted_scoped_worker_end_to_end_and_failed_finalization",
)


def sanitise(output, passwords):
    for password in passwords:
        output = output.replace(password, "<disposable-redacted>")
    return output


def run(args, *, env=None, timeout=120, passwords=(), report=False):
    result = subprocess.run([str(arg) for arg in args], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        print(sanitise(result.stdout, passwords)[-12000:], file=sys.stderr)
        raise RuntimeError(f"Disposable qualification command failed (exit {result.returncode})")
    if report:
        print(sanitise(result.stdout, passwords)[-12000:], flush=True)
    return result.stdout.strip()


def mapped_port(value):
    match = re.fullmatch(r"127\.0\.0\.1:([1-9][0-9]{0,4})", value)
    if not match or not 1024 <= int(match.group(1)) <= 65535 or int(match.group(1)) == 5432:
        raise ValueError("Expected a non-default ephemeral loopback port")
    return int(match.group(1))


def open_admin(port, database, password):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            return psycopg.connect(host="127.0.0.1", port=port, dbname=database,
                                   user="postgres", password=password, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError:
            time.sleep(.5)
    raise RuntimeError("Disposable PostgreSQL failed to become ready")


def provision(admin, database, schema, owner, runtime, owner_password, runtime_password):
    def execute(statement, **names):
        admin.execute(sql.SQL(statement).format(**{
            key: sql.Identifier(value) for key, value in names.items()}))
    if int(admin.execute("SHOW server_version_num").fetchone()[0]) != EXPECTED_PG:
        raise ValueError("Pinned image did not report expected PostgreSQL version")
    admin.execute("CREATE EXTENSION vector WITH SCHEMA public")
    if admin.execute("SELECT extversion FROM pg_catalog.pg_extension WHERE extname='vector'").fetchone()[0] != EXPECTED_VECTOR:
        raise ValueError("Pinned image did not report expected pgvector version")
    # PostgreSQL utility statements require literal values, not bound placeholders.
    for role, password in ((owner, owner_password), (runtime, runtime_password)):
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                              "NOINHERIT NOREPLICATION NOBYPASSRLS").format(
            sql.Identifier(role), sql.Literal(password)))
    execute("REVOKE ALL ON DATABASE {database} FROM PUBLIC", database=database)
    execute("GRANT CONNECT, CREATE ON DATABASE {database} TO {owner}", database=database, owner=owner)
    execute("GRANT CONNECT ON DATABASE {database} TO {runtime}", database=database, runtime=runtime)
    admin.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    execute("GRANT USAGE ON SCHEMA public TO {owner}, {runtime}", owner=owner, runtime=runtime)
    execute("CREATE SCHEMA {schema} AUTHORIZATION {owner}", schema=schema, owner=owner)
    execute("GRANT USAGE ON SCHEMA {schema} TO {runtime}", schema=schema, runtime=runtime)
    execute("ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA {schema} "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {runtime}",
            owner=owner, schema=schema, runtime=runtime)
    execute("ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA {schema} "
            "GRANT USAGE, SELECT ON SEQUENCES TO {runtime}", owner=owner, schema=schema, runtime=runtime)
    for role in (owner, runtime):
        execute("ALTER ROLE {role} IN DATABASE {database} SET search_path TO {schema}, public",
                role=role, database=database, schema=schema)


def database_url(port, database, role, password):
    return URL.create("postgresql+psycopg", username=role, password=password,
                      host="127.0.0.1", port=port, database=database).render_as_string(hide_password=False)


def assert_tests(xml_path):
    report = ET.parse(xml_path).getroot()
    cases = list(report.iter("testcase"))
    names = [case.get("name", "") for case in cases]
    if not cases or any(case.find("skipped") is not None or case.find("failure") is not None or
                        case.find("error") is not None for case in cases):
        raise ValueError("Targeted PostgreSQL tests did not all execute successfully")
    if any(not any(name.startswith(expected) for name in names) for expected in REQUIRED_TESTS):
        raise ValueError("Required native PostgreSQL scope test was not collected")
    print("Actual targeted native test cases passed:", len(cases), "; skipped: 0", flush=True)


def assert_profile(receipt, revision):
    if receipt.get("revision") != revision or receipt.get("profile_connection") is not True:
        raise ValueError("Missing exact-revision connection profiling receipt")
    cases = receipt.get("cases", [])
    expected = {(100, 32), (100, 384), (1000, 32), (1000, 384)}
    observed = {(case["target_rows"], case["dimensions"]) for case in cases}
    if observed != expected or len(cases) != len(expected):
        raise ValueError("Unexpected bounded profiling cases")
    for case in cases:
        if not case["rank_unchanged_after_foreign_rows"] or case["settings"]["pgvector"] != EXPECTED_VECTOR:
            raise ValueError("Scoped exact oracle / extension version mismatch")
        for limit in ("10", "50", "150"):
            timing = case["timings"][limit]
            if timing["samples"] != 5 or timing["returned"] != min(int(limit), case["target_rows"]):
                raise ValueError("Incomplete measured exact ranking")
            profile = timing["connection_profile"]
            for phase in ("binding_timeout", "job", "scope", "rank"):
                if profile["cursor_call_counts"][phase] != [1]:
                    raise ValueError("Missing expected actual cursor event")
            if any(profile["cursor_call_counts"][phase] != [0] for phase in ("binding", "timeout")):
                raise ValueError("Scoped read unexpectedly used separate binding or timeout round trips")
            required = ("start_to_checkout", "connection_residence", "checkin_to_return",
                        "connection_residual", "cursor_binding_timeout", "cursor_rank")
            if any(profile["phase_ms"][phase]["samples"] != 5 for phase in required):
                raise ValueError("Incomplete pool/cursor event profile")
            # Only compact timings, dimensions and sample count; no SQL or
            # parameters, no model/source contents, no credentials and no upload.
            print(json.dumps({"synthetic_rows": case["target_rows"], "dimensions": case["dimensions"],
                              "limit": int(limit), "query_samples": timing["samples"],
                              "measured_p50_ms": timing["p50_ms"], "measured_p95_ms": timing["p95_ms"],
                              "phase_p50_ms": {phase: profile["phase_ms"][phase]["p50_ms"] for phase in required},
                              "foreign_scope_rank_unchanged": True}), flush=True)
    print("Scoped exact connection profile verified; small synthetic samples only, not an SLA.", flush=True)


def assert_ann_research(receipt, revision):
    if receipt.get("revision") != revision or receipt.get("repeat_count") != 5:
        raise ValueError("Missing exact revision ANN research receipt")
    cases = receipt.get("cases", [])
    if len(cases) != 2 or {(c["target_rows"], c["dimensions"]) for c in cases} != {(1000, 32), (1000, 384)}:
        raise ValueError("Unexpected ANN research scope")
    measured = 0
    for case in cases:
        if (case["predicate_matches"] != 1000 or case["all_scope_rows"] != 2016
                or case["scope_exact_unchanged"] is not True
                or not 0 < case["index_bytes"] <= 64 * 1024**2
                or not math.isfinite(case["build_ms"]) or case["build_ms"] < 0):
            raise ValueError("Scoped ANN research membership or index receipt invalid")
        research = case["research"]
        plans = {}
        for mode in ("force_custom_plan", "force_generic_plan"):
            selected = research[mode]["selected_snapshot_index"]
            if type(selected) is not bool:
                raise ValueError("Prepared plan selection not evidenced")
            plans[mode] = selected
        for limit in ("10", "50"):
            sample = research[limit]
            selected = sample["forced_probe_index"]
            if type(selected) is not bool or type(sample["default_plan_index"]) is not bool:
                raise ValueError("Missing default/diagnostic index selection")
            recalls = sample["ann_recall_samples"]
            if selected:
                if (len(recalls) != 6 or any(not isinstance(v, (int, float))
                        or not math.isfinite(v) or not 0 <= v <= 1 for v in recalls)
                        or not isinstance(sample["first_query_ms"], (int, float))
                        or not math.isfinite(sample["first_query_ms"])
                        or sample["warm_query_ms"]["samples"] != 5):
                    raise ValueError("ANN index selected but measured recall/timing evidence incomplete")
                measured += 1
            elif recalls or sample["first_query_ms"] is not None or sample["warm_query_ms"] is not None:
                raise ValueError("Non-ANN plan was incorrectly labeled measured ANN")
            print(json.dumps({"synthetic_ann_rows": 1000, "dimensions": case["dimensions"],
                              "limit": int(limit), "build_ms": case["build_ms"],
                              "index_bytes": case["index_bytes"], "index_tuple_estimate": case["estimated_index_tuples"],
                              "predicate_membership": case["predicate_matches"],
                              "prepared_snapshot_index": plans,
                              "default_snapshot_index": sample["default_plan_index"],
                              "forced_probe_snapshot_index": selected,
                              "recall": recalls if selected else None,
                              "first_query_ms_not_cold_cache": sample["first_query_ms"],
                              "warm_query_ms_diagnostic": sample["warm_query_ms"],
                              "scoped_exact_unchanged": True}), flush=True)
    # A negative plan result is valid research evidence, not ANN qualification.
    print(f"Standalone ANN research: {measured}/4 limit cases measured actual intended-index recall; "
          "no production approximation selector or SLA qualification.", flush=True)


def assert_strict_ann_research(receipt, revision):
    cases = receipt.get("cases", [])
    if receipt.get("revision") != revision or len(cases) != 2 or {
        (case["rows"], case["dimensions"]) for case in cases
    } != {(1000, 32), (5000, 32)}:
        raise ValueError("Incorrect bounded strict ANN receipt revision/scope")
    for case in cases:
        if (case["synthetic_only"] is not True or case["query_vectors"] != 3
                or case["retained_buffer_rows"] != 0
                or case["recall_kind"] != "unordered_candidate_set_only_Not_rank_qualified"
                or set(case["negative_cases"]) != {"generic_plan", "stale_identity", "missing_index", "same_name_wrong_index"}
                or not 0 < case["index_bytes"] <= 64*1024**2):
            raise ValueError("Strict ANN negative, scope or rollback evidence missing")
        timings = case["timings"]
        if len(timings) != 6 or {(item["query_id"], item["limit"]) for item in timings} != {
                (query, limit) for query in range(3) for limit in (10, 50)}:
            raise ValueError("Incomplete strict ANN query coverage")
        measured = rejected = 0
        for row in timings:
            recalls = row["set_recalls"]
            strict = row["strict_actual_index_ms"]
            if row["exact_ms"]["samples"] != 3 or row["rejected_default_plan"] != 3-len(recalls):
                raise ValueError("Incomplete exact or strict measurement accounting")
            if recalls:
                if (strict is None or strict["samples"] != len(recalls)
                        or any(not isinstance(r,(int,float)) or not math.isfinite(r) or not 0 <= r <= 1 for r in recalls)):
                    raise ValueError("Invalid strict actual-index set-recall or timing receipt")
            elif strict is not None:
                raise ValueError("Rejected plan incorrectly presented as actual ANN latency")
            measured += len(recalls)
            rejected += row["rejected_default_plan"]
            print(json.dumps({"strict_ann_synthetic_rows":case["rows"],"dimensions":case["dimensions"],
                "query_id":row["query_id"],"limit":row["limit"],"exact_ms":row["exact_ms"],
                "strict_actual_index_total_ms":strict,"unordered_candidate_set_recalls":recalls,
                "rejected_default_plan":row["rejected_default_plan"],
                "ranking_qualified":False}), flush=True)
        if measured != case["measured"] or rejected != case["rejected_default_plan"] or measured + rejected != 18:
            raise ValueError("Strict ANN aggregate count mismatch")
        if measured and case["cross_session_visibility"] != "zero while accepted result transaction open":
            raise ValueError("Missing accepted actual execution visibility check")
        print(json.dumps({"strict_ann_synthetic_rows":case["rows"],"measured_actual_index":measured,
            "rejected_default_plan":rejected,"negative_cases":case["negative_cases"],
            "retained_buffer_rows":case["retained_buffer_rows"],"index_bytes":case["index_bytes"],
            "cross_session_visibility":case["cross_session_visibility"],
            "qualification":"unordered set only; no production ANN selector or ranking claim"}), flush=True)


def assert_paired_exact(receipt, revision):
    cases = receipt.get("cases", [])
    if receipt.get("revision") != revision or len(cases) != 4 or {
        (case["target_rows"], case["dimensions"]) for case in cases
    } != {(1000,32),(1000,384),(5000,32),(5000,384)}:
        raise ValueError("Incorrect bounded paired exact receipt revision/scope")
    for case in cases:
        if (case["oracle_exact_before_and_every_pair_after_foreign_rows"] is not True
                or case["balanced_order"] != {"AB":15,"BA":15}
                or not 0 < case["scope_storage_bytes"] <= 256*1024**2):
            raise ValueError("Paired exact authority/oracle/order/storage evidence incomplete")
        cells=case["cells"]
        if len(cells)!=6 or {(c["query_id"],c["limit"]) for c in cells}!={(q,k) for q in range(3) for k in (10,50)}:
            raise ValueError("Incomplete paired exact question/limit cells")
        for row in [case["aggregate"],*cells]:
            expected=30 if row is case["aggregate"] else 5
            if (row["pairs"]!=expected or row["actual_cursor_calls_A"]!=5 or row["actual_cursor_calls_B"]!=4
                    or row["B_faster_pairs"]+row["B_slower_pairs"]+row["tied_pairs"]!=expected
                    or any(row[k]["samples"]!=expected for k in ("A_historical_ms","B_current_ms","paired_B_minus_A_ms"))
                    or not math.isfinite(row["median_paired_delta_ms"])):
                raise ValueError("Incomplete paired exact timing/cursor count evidence")
        print(json.dumps({"paired_exact_rows":case["target_rows"],"dimensions":case["dimensions"],
            "foreign_rows":case["foreign_rows"],"scope_storage_bytes":case["scope_storage_bytes"],
            "balanced_order":case["balanced_order"],"aggregate":case["aggregate"],"cells":cells,
            "independent_oracle_every_pair":True,
            "qualification":"synthetic same-run paired loopback timings; not SLA"}),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-ci", required=True, action="store_true")
    args = parser.parse_args()
    require_development_push(os.environ, sys.platform)
    suffix = secrets.token_hex(6)
    container = "originspan-native-" + suffix
    database = "originspan_bench_" + suffix
    schema = "app_" + suffix
    owner = "owner_" + suffix
    runtime = "runtime_" + suffix
    admin_password, owner_password, runtime_password = (secrets.token_hex(24) for _ in range(3))
    passwords = (admin_password, owner_password, runtime_password)
    env = {key: val for key, val in os.environ.items()
           if not key.upper().startswith(("ORIGINSPAN_", "DIAMOND_", "PG", "POSTGRES_", "PYTHONPATH", "PYTHONHOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"))}
    env["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    docker_env = {**env, "POSTGRES_PASSWORD": admin_password, "POSTGRES_DB": database,
                  "POSTGRES_INITDB_ARGS": "--auth-host=scram-sha-256"}
    try:
        run(["docker", "run", "--detach", "--rm", "--pull=always", "--platform", "linux/amd64",
             "--name", container, "--env", "POSTGRES_PASSWORD", "--env", "POSTGRES_DB",
             "--env", "POSTGRES_INITDB_ARGS", "--publish", "127.0.0.1::5432",
             "--memory=768m", "--cpus=2", "--shm-size=128m",
             "--tmpfs", "/var/lib/postgresql/data:rw,size=512m",
             IMAGE, "postgres", "-c", "shared_buffers=64MB", "-c", "max_connections=30",
             "-c", "temp_file_limit=65536"], env=docker_env, passwords=passwords, timeout=150)
        port = mapped_port(run(["docker", "port", container, "5432/tcp"], env=env, passwords=passwords))
        with open_admin(port, database, admin_password) as admin:
            provision(admin, database, schema, owner, runtime, owner_password, runtime_password)
        owner_url = database_url(port, database, owner, owner_password)
        runtime_url = database_url(port, database, runtime, runtime_password)
        env.update(DIAMOND_TEST_PG_URL=owner_url, DIAMOND_TEST_PG_RUNTIME_URL=runtime_url,
                   ORIGINSPAN_BENCH_OWNER_URL=owner_url, ORIGINSPAN_BENCH_RUNTIME_URL=runtime_url,
                   ORIGINSPAN_PGVECTOR="false", ORIGINSPAN_PGVECTOR_MODE="hnsw")
        # Keep all test state, JUnit and timing reports temporary and private.
        with tempfile.TemporaryDirectory(prefix="originspan-native-ci-") as directory:
            work = Path(directory)
            junit = work / "native-tests.xml"
            run([sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", *TESTS],
                env=env, timeout=180, passwords=passwords, report=True)
            assert_tests(junit)
            revision = run(["git", "rev-parse", "HEAD"], env=env, passwords=passwords)
            output = work / "profile.json"
            run([sys.executable, "scripts/benchmark_scoped_native.py", "--confirm-disposable",
                 "--revision", revision, "--sizes", "100", "1000", "--dimensions", "32", "384",
                 "--warmups", "1", "--repetitions", "5", "--profile-connection", "--output", output],
                env=env, timeout=150, passwords=passwords, report=True)
            assert_profile(json.loads(output.read_text(encoding="utf-8")), revision)
            ann_output = work / "ann-research.json"
            run([sys.executable, "scripts/research_scoped_hnsw.py", "--confirm-disposable",
                 "--revision", revision, "--output", ann_output],
                env=env, timeout=90, passwords=passwords, report=True)
            assert_ann_research(json.loads(ann_output.read_text(encoding="utf-8")), revision)
            strict_output = work / "strict-ann-research.json"
            run([sys.executable, "scripts/research_scoped_hnsw_strict.py", "--confirm-disposable",
                 "--revision", revision, "--output", strict_output],
                env=env, timeout=150, passwords=passwords, report=True)
            assert_strict_ann_research(json.loads(strict_output.read_text(encoding="utf-8")), revision)
            paired_output = work / "paired-exact.json"
            run([sys.executable, "scripts/benchmark_exact_paired.py", "--confirm-disposable",
                 "--revision", revision, "--output", paired_output],
                env=env, timeout=150, passwords=passwords, report=True)
            assert_paired_exact(json.loads(paired_output.read_text(encoding="utf-8")), revision)
    except Exception as exc:
        # Generated passwords are never included in CI diagnostics.
        print(sanitise(str(exc), passwords), file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        # Only the randomly named container created here is ever removed.
        subprocess.run(["docker", "rm", "-f", container], env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)


if __name__ == "__main__":
    main()
