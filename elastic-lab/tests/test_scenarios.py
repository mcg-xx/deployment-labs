"""Exercise the actual guided setup and validation code without a Docker daemon."""

import base64
from contextlib import redirect_stdout
from importlib import import_module
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_ui import ui

scenarios = import_module("elastic-lab.ui.scenarios")


class LocalAPI:
    def __init__(self):
        self.existing = set()
        self.puts = {}
        self.actions = []
        self.events = []
        self.health = {"status": "green", "active_shards": 6}
        self.count = None
        self.response = None
        self.acknowledge = True

    def __call__(self, method, path, body=None, *, missing_ok=False):
        if method == "GET" and missing_ok:
            return {} if path in self.existing else None
        if method == "PUT":
            self.puts[path] = body
            return {"acknowledged": self.acknowledge}
        if method == "POST" and path == "lab-events/_bulk?refresh=true":
            assert isinstance(body, bytes) and body.endswith(b"\n")
            lines = [json.loads(line) for line in body.splitlines()]
            self.actions = lines[::2]
            self.events = lines[1::2]
            if self.response is not None:
                return self.response
            return {"errors": False, "items": [{"create": {"status": 201}} for _ in self.events]}
        if method == "GET" and path == "lab-events/_count":
            return {"count": len(self.events) if self.count is None else self.count}
        if method == "GET" and path.startswith("_cluster/health/lab-events?wait_for_status=green"):
            return self.health
        raise AssertionError(f"Unexpected API request: {method} {path}")


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workdir = Path(temporary.name)
        for key, value in {"PRODUCT": "elastic", ".env": "COMPOSE_PROJECT_NAME=es_local\nPORT_OFFSET=1000\n",
                           "stack-compose.yml": "services: {}", "VERSION": "9.4.0", "SETUP": "minimal"}.items():
            (self.workdir / key).write_text(value)
        self.marker = self.workdir / "datagen-compose.yml"
        self.guide = self.workdir / "SCENARIO.json"
        self.primary, self.secondary = LocalAPI(), LocalAPI()
        self.log = io.StringIO()

    def install(self, setup, version="9.4.0"):
        (self.workdir / "SETUP").write_text(setup)
        (self.workdir / "VERSION").write_text(version)
        with patch.object(scenarios, "LocalCluster", side_effect=[self.primary, self.secondary]) as clients, redirect_stdout(self.log):
            scenarios.install(self.workdir, version, "private-value")
        self.assertNotIn("private-value", self.log.getvalue())
        return [call.args[0] for call in clients.call_args_list]

    def test_scenario_presets_and_console_requests(self):
        self.assertEqual(len(scenarios.SCENARIOS), 8)
        for name, scenario in scenarios.SCENARIOS.items():
            with self.subTest(name=name):
                self.assertEqual(ui.selected_features([], name), ["stack", "datagen"])
                self.assertFalse(ui.compatible("7.17.0", ["stack"], name))
                self.assertTrue(ui.compatible("8.0.0", ["stack", "datagen"], name))
                self.assertTrue(ui.compatible("9.4.0", ["stack", "datagen"], name))
                self.assertEqual(ui.deployment_ports(300, name, ["stack", "datagen"]),
                                 ui.deployment_ports(300, scenario["preset"], ["stack"]))
                self.assertEqual(len(scenario["steps"]), 3)
                for step in scenario["steps"]:
                    lines = step.splitlines()
                    if len(lines) > 1:
                        self.assertRegex(lines[1], r"^(GET|POST) ")
                    if len(lines) > 2:
                        self.assertIsInstance(json.loads("\n".join(lines[2:])), dict)
                ports = self.install(name)
                self.assertEqual(ports, [10200, 10201] if name == "cluster-comparison" else [10200])
                self.assertEqual(len(self.primary.events), 24)
                self.assertEqual(json.loads(self.guide.read_text()), scenario)
                self.assertEqual(json.loads(self.marker.read_text()), {"services": {}})
                for file in (self.guide, self.marker):
                    self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                    file.unlink()
                self.primary = LocalAPI()

    def test_search_and_aggregation_results_match_guide(self):
        self.install("service-latency")
        self.assertEqual([a["create"]["_id"] for a in self.primary.actions], list(map(str, range(1, 25))))
        self.assertEqual([e["service"] for e in self.primary.events if e["status"] == 503], ["checkout"] * 4)
        for service, mean in (("checkout", 335), ("search", 135), ("catalog", 75)):
            times = [e["duration_ms"] for e in self.primary.events if e["service"] == service]
            self.assertEqual(len(times), 8)
            self.assertEqual(sum(times) / len(times), mean)

    def test_optional_sample_data_supports_each_major_and_does_not_duplicate_on_retry(self):
        for major in (6, 7, 8, 9):
            with self.subTest(major=major):
                version = f"{major}.0.0"
                self.assertTrue(ui.compatible(version, ["stack", "datagen"]))
                self.assertEqual(self.install("cluster", version), [10200])
                self.assertEqual(self.install("cluster", version), [])
                self.assertFalse(self.guide.exists())
                self.assertEqual(list(self.primary.puts), ["lab-events"])
                mappings = self.primary.puts["lab-events"]["mappings"]
                if major == 6:
                    mappings = mappings["event"]
                    self.assertTrue(all(action["create"]["_type"] == "event" for action in self.primary.actions))
                else:
                    self.assertTrue(all("_type" not in action["create"] for action in self.primary.actions))
                self.assertEqual(mappings["properties"]["status"]["type"], "integer")
                self.assertEqual(len(self.primary.events), 24)
                self.marker.unlink()

    def test_alias_ingest_and_lifecycle_resources_use_the_expected_defaults(self):
        for name, endpoint in (("ingest-enrichment", "_ingest/pipeline/lab-severity"),
                               ("sensitive-data", "_ingest/pipeline/lab-remove-contact"),
                               ("lifecycle-policy", "_ilm/policy/lab-hot-warm"), ("filtered-alias", None)):
            with self.subTest(name=name):
                self.primary = LocalAPI()
                self.install(name)
                index = self.primary.puts["lab-events"]
                if endpoint is None:
                    self.assertEqual(index["aliases"]["lab-errors"]["filter"]["range"]["status"]["gte"], 500)
                elif name == "lifecycle-policy":
                    self.assertEqual(index["settings"]["index.lifecycle.name"], "lab-hot-warm")
                    phases = self.primary.puts[endpoint]["policy"]["phases"]
                    self.assertNotIn("delete", phases)
                    self.assertEqual(phases["warm"]["min_age"], "7d")
                else:
                    self.assertEqual(index["settings"]["index.default_pipeline"], endpoint.split("/")[-1])
                    processors = self.primary.puts[endpoint]["processors"]
                    if name == "sensitive-data":
                        self.assertEqual(processors[0]["remove"]["field"], "contact")
                        self.assertTrue(all(e["contact"].endswith("@example.invalid") for e in self.primary.events))
                    else:
                        self.assertEqual(processors[0]["set"]["value"], "error")
                self.marker.unlink()

    def test_comparison_checks_both_clusters_before_creating_either_index(self):
        self.secondary.existing.add("lab-events")
        with self.assertRaisesRegex(ValueError, "was kept"):
            self.install("cluster-comparison")
        self.assertEqual(self.primary.puts, {})
        self.assertFalse(self.marker.exists())
        self.secondary.existing.clear()
        self.install("cluster-comparison")
        self.assertEqual(len(self.primary.events), 24)
        self.assertEqual(len(self.secondary.events), 12)

    def test_existing_indexes_aliases_pipelines_and_policies_are_kept(self):
        for name, path in (("minimal", "lab-events"), ("filtered-alias", "lab-errors"),
                           ("ingest-enrichment", "_ingest/pipeline/lab-severity"),
                           ("lifecycle-policy", "_ilm/policy/lab-hot-warm")):
            self.primary.existing = {path}
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "was kept"):
                self.install(name)
            self.assertFalse(self.primary.puts)
            self.assertFalse(self.marker.exists())
            self.assertFalse(self.guide.exists())

    def test_incomplete_or_unacknowledged_writes_do_not_mark_a_scenario_ready(self):
        for response in ({"errors": True}, {"errors": False, "items": []},
                         {"errors": False, "items": [None] * 24},
                         {"errors": False, "items": [{"create": {"status": 409}}] * 24}):
            self.primary.response = response
            with self.assertRaisesRegex(RuntimeError, "every sample event"):
                self.install("log-search")
        self.primary.response = None
        self.primary.count = 23
        with self.assertRaisesRegex(RuntimeError, "event count"):
            self.install("log-search")
        self.primary.count = None
        self.primary.health["active_shards"] = 3
        with self.assertRaisesRegex(RuntimeError, "three active replicas"):
            self.install("replica-recovery")
        self.primary.acknowledge = False
        with self.assertRaisesRegex(RuntimeError, "acknowledge"):
            self.install("log-search")
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.guide.exists())

    def test_invalid_deployments_and_symlinks_are_rejected_before_connection(self):
        with patch.object(scenarios, "LocalCluster") as client:
            with self.assertRaises(ValueError):
                scenarios.install(self.workdir, "8.0.0", "test")
            (self.workdir / "SETUP").write_text("unknown")
            with self.assertRaisesRegex(ValueError, "setup is invalid"):
                scenarios.install(self.workdir, "9.4.0", "test")
            (self.workdir / "SETUP").write_text("replica-recovery")
            (self.workdir / "VERSION").write_text("7.17.0")
            with self.assertRaises(ValueError):
                scenarios.install(self.workdir, "7.17.0", "test")
            (self.workdir / "SETUP").write_text("cluster")
            self.marker.symlink_to(self.workdir / ".env")
            with self.assertRaises(ValueError):
                scenarios.install(self.workdir, "7.17.0", "test")
            client.assert_not_called()

    def test_client_uses_the_deployment_ca_and_never_redirects_or_echoes_credentials(self):
        with patch.object(scenarios.ssl, "create_default_context") as tls, patch.object(scenarios.http.client, "HTTPSConnection") as https:
            request = scenarios.LocalCluster(10200, self.workdir, "test-secret")
            tls.assert_called_once_with(cafile=str(self.workdir / "ca.crt"))
            connection = https.return_value
            response = connection.getresponse.return_value
            response.status = 404
            self.assertIsNone(request("GET", "lab-events", missing_ok=True))
            https.assert_called_once_with("localhost", 10200, context=tls.return_value, timeout=40)
            response.status = 302
            with self.assertRaisesRegex(RuntimeError, "HTTP 302") as failure:
                request("POST", "lab-events/_bulk", b"{}\n")
            self.assertNotIn("test-secret", str(failure.exception))
            self.assertEqual(https.call_count, 2)
            self.assertEqual(connection.close.call_count, 2)
            headers = connection.request.call_args.kwargs["headers"]
            self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(b"elastic:test-secret").decode())
            self.assertEqual(headers["Content-Type"], "application/x-ndjson")
