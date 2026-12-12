#!/usr/bin/env python3
"""Opt-in Docker checks for the Elastic exercises. Creates and removes temporary labs."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from deployment_labs.elastic.ui.deployments import Catalog, read_identity
from deployment_labs.elastic.ui.scenarios import LocalCluster, SCENARIOS
from deployment_labs.dashboard import safe_log


def launch(workdir, *args):
    result = subprocess.run(["bash", str(ROOT / "deployment_labs/elastic/script.sh"), *args], cwd=ROOT, text=True,
                            env=dict(os.environ, WORKDIR=str(workdir), TERM="dumb"),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        for line in result.stdout.splitlines()[-12:]:
            print(safe_log(line), file=sys.stderr)
        raise RuntimeError(f"Elastic {args[0]} failed with exit code {result.returncode}.")


def expect(actual, expected):
    if actual != expected:
        raise RuntimeError(f"Expected {expected!r}, received {actual!r}.")
    return actual


def replica_recovery(request, workdir, project):
    """Stop only this temporary deployment's second hot node, then restore it."""
    command = ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
               "--filter", f"label=com.docker.compose.project.working_dir={workdir}",
               "--filter", "label=com.docker.compose.service=es02"]
    container = subprocess.check_output(command, text=True, timeout=15).strip()
    if not re.fullmatch(r"[a-f0-9]{12,64}", container):
        raise RuntimeError("Could not verify a unique es02 container in the temporary lab.")
    health = "_cluster/health/lab-events"
    expect(request("GET", health)["active_shards"], 6)
    subprocess.run(["docker", "stop", "--time", "30", container], check=True, timeout=60, stdout=subprocess.DEVNULL)
    try:
        # The cluster may briefly elect a new master after es02 leaves.
        deadline = time.monotonic() + 60
        while True:
            try:
                status = request("GET", health)
                if status["number_of_nodes"] == 2 and status["active_shards"] == 3:
                    break
            except (OSError, RuntimeError):
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("The reduced cluster did not reach three active shards.")
            time.sleep(1)
        available = expect(request("GET", "lab-events/_count")["count"], 24)
    finally:
        subprocess.run(["docker", "start", container], check=True, timeout=60, stdout=subprocess.DEVNULL)
    status = request("GET", health + "?wait_for_status=green&timeout=30s")
    expect(status["status"], "green")
    return {"availableDuringStop": available, "recoveredCopies": expect(status["active_shards"], 6)}


def verify(workdir, name):
    project, offset = read_identity(workdir)
    password, = [line.partition("=")[2] for line in (workdir / ".env").read_text().splitlines()
                 if line.startswith("ELASTIC_PASSWORD=")]
    request = LocalCluster(9200 + offset, workdir, password)
    if (workdir / ".dashboard-incomplete").exists():
        raise RuntimeError("The CLI left the deployment marked incomplete.")
    expect(json.loads((workdir / "SCENARIO.json").read_text()), SCENARIOS[name])
    evidence = {"documents": expect(request("GET", "lab-events/_count")["count"], 24)}
    if name == "log-search":
        errors = request("GET", "lab-events/_search?q=status:503")["hits"]["hits"]
        evidence["checkoutErrors"] = expect([hit["_source"]["service"] for hit in errors], ["checkout"] * 4)
    elif name == "service-latency":
        body = json.loads(SCENARIOS[name]["steps"][1].splitlines()[-1])
        buckets = request("POST", "lab-events/_search", body)["aggregations"]["services"]["buckets"]
        evidence["meanMs"] = expect({b["key"]: b["mean_ms"]["value"] for b in buckets},
                                    {"catalog": 75, "search": 135, "checkout": 335})
    elif name == "ingest-enrichment":
        evidence["errors"] = expect(request("GET", "lab-events/_count?q=severity:error")["count"], 4)
    elif name == "sensitive-data":
        evidence["remainingContacts"] = expect(request("GET", "lab-events/_count?q=_exists_:contact")["count"], 0)
    elif name == "filtered-alias":
        evidence["aliasCount"] = expect(request("GET", "lab-errors/_count")["count"], 4)
    elif name == "lifecycle-policy":
        info = request("GET", "lab-events/_ilm/explain")["indices"]["lab-events"]
        expect(info["managed"], True)
        evidence["policy"] = expect(info["policy"], "lab-hot-warm")
    elif name == "replica-recovery":
        evidence.update(replica_recovery(request, workdir, project))
    elif name == "cluster-comparison":
        secondary = LocalCluster(9201 + offset, workdir, password)
        expect(request("GET", "")["cluster_name"], "lab-primary")
        expect(secondary("GET", "")["cluster_name"], "lab-secondary")
        evidence["secondaryDocuments"] = expect(secondary("GET", "lab-events/_count")["count"], 12)
    return evidence


def exercise(name, version, base):
    workdir = base / name
    result = {"scenario": name, "version": version, "testedAt": datetime.now(timezone.utc).isoformat()}
    try:
        launch(workdir, "stack", version, name)
        launch(workdir, "datagen", version)
        result.update(status="passed", evidence=verify(workdir, name))
    except Exception as error:
        result.update(status="failed", error=safe_log(str(error)))
    finally:
        try:
            if workdir.exists() or Catalog().get(workdir):
                launch(workdir, "cleanup", version)
            if workdir.exists() or Catalog().get(workdir):
                raise RuntimeError("The test directory or its deployment reservation remains.")
        except Exception as error:
            result.update(status="failed", cleanupError=safe_log(str(error)), retainedDirectory=str(workdir))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", nargs="*", help="Exercise IDs. Defaults to all eight.")
    parser.add_argument("--version", default="9.4.0", help="Elastic 8.x or 9.x release")
    parser.add_argument("--report", type=Path, help="Write the JSON results to this path")
    args = parser.parse_args()
    selected = args.scenarios or list(SCENARIOS)
    if any(name not in SCENARIOS for name in selected) or not re.fullmatch(r"[89]\.[0-9]{1,2}\.[0-9]{1,2}", args.version):
        parser.error("Choose valid scenario IDs and a supported Elastic 8.x or 9.x version.")
    base = Path(tempfile.mkdtemp(prefix="elastic-live-scenarios-")).resolve()
    results = []
    try:
        for name in selected:
            print(f"Testing {name} in {base / name}", flush=True)
            result = exercise(name, args.version, base)
            print(json.dumps(result), flush=True)
            results.append(result)
            if args.report:
                args.report.write_text(json.dumps(results, indent=2) + "\n")
            if "cleanupError" in result:
                break
    finally:
        if not any(base.iterdir()):
            base.rmdir()
    return int(any(result["status"] != "passed" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
