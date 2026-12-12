"""Guided exercises and a bounded synthetic dataset for the local Elastic lab."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import http.client
import json
from pathlib import Path
import ssl
import sys

if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from deployment_labs.elastic.ui.topologies import PRESETS
from deployment_labs.catalog import VERSIONS, read_identity
from deployment_labs.files import private_write


SCENARIOS = {
    "log-search": {
        "preset": "minimal", "title": "Investigate web errors",
        "description": "Narrow a set of synthetic requests to the service returning HTTP 503.",
        "steps": ["Count the sample requests.\nGET lab-events/_count",
                  "Find the failed requests.\nGET lab-events/_count?q=status:503",
                  "Compare the service and path fields.\nGET lab-events/_search?q=status:503"],
        "success": "Four of 24 requests returned 503. All four came from checkout.",
    },
    "service-latency": {
        "preset": "minimal", "title": "Compare service latency",
        "description": "Use a terms aggregation and a metric to compare response times.",
        "steps": ["Inspect one request.\nGET lab-events/_search?size=1",
                  'Group by service and calculate average latency.\nGET lab-events/_search\n{"size":0,"aggs":{"services":{"terms":{"field":"service"},"aggs":{"mean_ms":{"avg":{"field":"duration_ms"}}}}}}',
                  "Compare each bucket’s doc_count and mean_ms.value."],
        "success": "Each service has eight requests. Checkout averages 335 ms, search 135 ms and catalog 75 ms.",
    },
    "ingest-enrichment": {
        "preset": "minimal", "title": "Enrich events at ingest",
        "description": "Classify each request in a default ingest pipeline before indexing.",
        "steps": ["Inspect the two conditional processors.\nGET _ingest/pipeline/lab-severity",
                  'Simulate one failure without indexing it.\nPOST _ingest/pipeline/lab-severity/_simulate\n{"docs":[{"_source":{"status":503}}]}',
                  "Count requests marked as errors.\nGET lab-events/_count?q=severity:error"],
        "success": "The simulated event has severity error. Four indexed events have the same classification.",
    },
    "sensitive-data": {
        "preset": "minimal", "title": "Remove contact details",
        "description": "Strip a synthetic contact field before storing a request.",
        "steps": ["Inspect the removal pipeline.\nGET _ingest/pipeline/lab-remove-contact",
                  'Simulate a record and inspect _source.\nPOST _ingest/pipeline/lab-remove-contact/_simulate\n{"docs":[{"_source":{"contact":"demo@example.invalid","status":200}}]}',
                  "Count indexed records that still contain contact.\nGET lab-events/_count?q=_exists_:contact"],
        "success": "The simulated record retains status and loses contact. None of the 24 indexed records contains contact.",
    },
    "filtered-alias": {
        "preset": "minimal", "title": "Filter requests with an alias",
        "description": "Compare a filtered alias with its source index without duplicating data.",
        "steps": ["Inspect the range filter.\nGET lab-events/_alias/lab-errors",
                  "Count all requests.\nGET lab-events/_count",
                  "Count the requests visible through the alias.\nGET lab-errors/_count"],
        "success": "The alias returns the four server errors. The source index keeps all 24 requests.",
    },
    "lifecycle-policy": {
        "preset": "lifecycle", "title": "Follow a lifecycle policy",
        "description": "Inspect a managed index and its transition from hot to warm storage.",
        "steps": ["Check the hot and warm node roles.\nGET _nodes?filter_path=nodes.*.name,nodes.*.roles",
                  "Read the warm phase and minimum age.\nGET _ilm/policy/lab-hot-warm",
                  "Check which policy manages the new index.\nGET lab-events/_ilm/explain"],
        "success": "The index is managed by lab-hot-warm. Its warm phase starts after seven days and makes the index read-only.",
    },
    "replica-recovery": {
        "preset": "cluster", "title": "Recover a replica",
        "description": "Watch three primary shards and their replicas during a node interruption.",
        "steps": ["Inspect the six shard copies.\nGET _cat/shards/lab-events?v",
                  "In Monitor, stop only es02. In Console, check that all requests remain searchable.\nGET lab-events/_count",
                  "Start es02 again. Wait for recovery and inspect the shard copies again.\nGET _cluster/health/lab-events?wait_for_status=green&timeout=60s"],
        "success": "All 24 requests remain available and the index returns to green with six active shard copies.",
    },
    "cluster-comparison": {
        "preset": "multi-cluster", "title": "Compare independent clusters",
        "description": "Compare two isolated clusters with the same index name and different data.",
        "steps": ["Identify the primary cluster in Console.\nGET /",
                  "Count requests on the primary.\nGET lab-events/_count",
                  "In Monitor, choose Open API for es02. Sign in as elastic using the copied password. Append /lab-events/_count to that browser address."],
        "success": "Kibana queries lab-primary with 24 events. The independent lab-secondary endpoint returns 12.",
    },
}


def preset_for(setup):
    return SCENARIOS.get(setup, {}).get("preset", setup)


def sample_events(count=24):
    """Fixed distributions and recent timestamps keep exercises reproducible in Kibana."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    for i in range(count):
        service = ("catalog", "checkout", "search")[i % 3]
        yield {"@timestamp": (now - timedelta(seconds=30 * i)).isoformat(),
               "service": service, "path": f"/api/{service}",
               "status": (200, 200, 200, 404, 503, 200)[i % 6],
               "duration_ms": (40, 300, 100)[i % 3] + 10 * (i // 3)}


class LocalCluster:
    """Connect only to the selected deployment using its own CA. Never follow redirects."""

    def __init__(self, port, workdir, password):
        self.port = port
        self.context = ssl.create_default_context(cafile=str(workdir / "ca.crt"))
        self.auth = "Basic " + base64.b64encode(f"elastic:{password}".encode()).decode("ascii")

    def __call__(self, method, path, body=None, *, missing_ok=False):
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        if isinstance(body, bytes):
            headers["Content-Type"] = "application/x-ndjson"
        elif body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        connection = http.client.HTTPSConnection("localhost", self.port, context=self.context, timeout=40)
        try:
            connection.request(method, "/" + path, body=body, headers=headers)
            response = connection.getresponse()
            if response.status == 404 and missing_ok:
                return None
            if response.status not in (200, 201):
                raise RuntimeError(f"Elasticsearch returned HTTP {response.status} for {method} /{path}.")
            data = json.loads(response.read(2_000_000))
            if not isinstance(data, dict):
                raise ValueError("Invalid response from the local cluster.")
            return data
        finally:
            connection.close()


def index_config(setup, major):
    mapping = {"dynamic": "strict", "properties": {
        "@timestamp": {"type": "date"}, "service": {"type": "keyword"}, "path": {"type": "keyword"},
        "status": {"type": "integer"}, "duration_ms": {"type": "integer"}, "severity": {"type": "keyword"},
    }}
    replicated = setup == "replica-recovery"
    settings = {"number_of_shards": 3 if replicated else 1, "number_of_replicas": 1 if replicated else 0}
    index = {"settings": settings, "mappings": {"event": mapping} if major == 6 else mapping}
    resources = {}
    if setup == "ingest-enrichment":
        settings["index.default_pipeline"] = "lab-severity"
        resources["_ingest/pipeline/lab-severity"] = {"processors": [
            {"set": {"field": "severity", "value": "error", "if": "ctx.status >= 500"}},
            {"set": {"field": "severity", "value": "normal", "if": "ctx.status < 500"}},
        ]}
    elif setup == "sensitive-data":
        settings["index.default_pipeline"] = "lab-remove-contact"
        resources["_ingest/pipeline/lab-remove-contact"] = {
            "processors": [{"remove": {"field": "contact", "ignore_missing": True}}]}
    elif setup == "lifecycle-policy":
        settings["index.lifecycle.name"] = "lab-hot-warm"
        resources["_ilm/policy/lab-hot-warm"] = {"policy": {"phases": {
            "hot": {"actions": {}}, "warm": {"min_age": "7d", "actions": {"readonly": {}}}}}}
    elif setup == "filtered-alias":
        index["aliases"] = {"lab-errors": {"filter": {"range": {"status": {"gte": 500}}}}}
    return index, resources


def check_names(request, index, resources):
    """Check all resources before writing to either side of a comparison."""
    for path in ["lab-events", *index.get("aliases", {}), *resources]:
        if request("GET", path, missing_ok=True) is not None:
            raise ValueError(f"Existing resource /{path} was kept. Use a fresh lab for this exercise.")


def seed(request, setup, major, count, index, resources):
    for path, config in [*resources.items(), ("lab-events", index)]:
        if request("PUT", path, config).get("acknowledged") is not True:
            raise RuntimeError(f"Elasticsearch did not acknowledge creation of /{path}.")
    lines = []
    for i, event in enumerate(sample_events(count), 1):
        action = {"_id": str(i)}
        if major == 6:
            action["_type"] = "event"
        if setup == "sensitive-data":
            event["contact"] = f"request{i}@example.invalid"
        lines.extend([json.dumps({"create": action}), json.dumps(event)])
    response = request("POST", "lab-events/_bulk?refresh=true", ("\n".join(lines) + "\n").encode())
    items = response.get("items")
    if (response.get("errors") is not False or not isinstance(items, list) or len(items) != count
            or any(not isinstance(item, dict) or not isinstance(item.get("create"), dict)
                   or item["create"].get("status") != 201 for item in items)):
        raise RuntimeError("The cluster did not create every sample event. Inspect lab-events before retrying.")
    if request("GET", "lab-events/_count").get("count") != count:
        raise RuntimeError("The sample event count does not match the exercise.")
    if setup == "replica-recovery":
        health = request("GET", "_cluster/health/lab-events?wait_for_status=green&timeout=30s")
        if health.get("status") != "green" or health.get("active_shards") != 6:
            raise RuntimeError("The sample index needs three primary shards and three active replicas.")


def install(workdir, version, password):
    if not VERSIONS["elastic"].fullmatch(version) or (workdir / "VERSION").read_text().strip() != version:
        raise ValueError("Choose the installed Elastic version when adding sample data.")
    identity = read_identity("elastic", workdir)
    if not identity or not password or not (workdir / "stack-compose.yml").is_file():
        raise ValueError("Sample data requires an initialized deployment.")
    setup = (workdir / "SETUP").read_text().strip() if (workdir / "SETUP").exists() else "cluster"
    major = int(version.split(".")[0])
    if preset_for(setup) not in {"cluster", *PRESETS}:
        raise ValueError("The saved Elastic setup is invalid.")
    if setup != "cluster" and major < 8:
        raise ValueError("This lab setup requires Elastic 8 or later.")
    marker = workdir / "datagen-compose.yml"
    if marker.is_symlink() or (marker.exists() and not marker.is_file()):
        raise ValueError("Invalid sample data marker.")
    if marker.exists():
        print("Sample data is already configured. Existing data was kept.")
        return
    offset = identity[1]
    index, resources = index_config(setup, major)
    targets = [(LocalCluster(9200 + offset, workdir, password), 24)]
    if setup == "cluster-comparison":
        targets.append((LocalCluster(9201 + offset, workdir, password), 12))
    for request, _ in targets:
        check_names(request, index, resources)
    for request, count in targets:
        seed(request, setup, major, count, index, resources)
    if setup in SCENARIOS:
        private_write(workdir / "SCENARIO.json", json.dumps(SCENARIOS[setup], indent=2) + "\n")
        print(f"Prepared {SCENARIOS[setup]['title']}. Follow the scenario instructions on Overview.")
    # Like Cribl Datagen, this component runs in the product and has no separate container.
    private_write(marker, '{"services": {}}\n')
    print("Sample data is ready. In Kibana Dev Tools, run GET lab-events/_count.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("preset").add_argument("setup", choices=SCENARIOS)
    actions.add_parser("list")
    data = actions.add_parser("install")
    data.add_argument("workdir", type=Path)
    data.add_argument("version")
    args = parser.parse_args()
    if args.action == "preset":
        print(preset_for(args.setup))
    elif args.action == "list":
        for key, scenario in SCENARIOS.items():
            print(f"  {key:<22} {scenario['title']}")
    else:
        try:
            install(args.workdir, args.version, sys.stdin.readline().rstrip("\n"))
        except (ValueError, OSError, RuntimeError, http.client.HTTPException) as error:
            parser.exit(1, f"Sample data setup failed. {error}\n")


if __name__ == "__main__":
    main()
