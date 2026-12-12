"""Deployment summaries use one mocked Docker snapshot. No containers are changed."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.products import CriblProduct, ElasticProduct


class SummaryTests:
    def container(self, state="running", health="", service=None, exit_code=0):
        return {"state": state, "health": health, "service": service or self.worker,
                "status": f"Exited ({exit_code}) 1 minute ago" if state == "exited" else "Up 1 minute"}

    def test_combinations_and_precedence_are_independent_of_container_order(self):
        running = self.container()
        starting = self.container(health="starting")
        stopped = self.container("exited")
        completed = [self.container("exited", service=service) for service in self.ui.ONE_SHOT_SERVICES]
        cases = [
            ([], "STOPPED"),
            ([running], "UP"),
            ([running, self.container(health="healthy"), *completed], "UP"),
            (completed, "STOPPED"),
            ([starting, running, *completed], "STARTING"),
            ([self.container("created"), running], "STARTING"),
            ([self.container(service="setup"), running], "STARTING"),
            ([stopped, *completed], "STOPPED"),
            ([self.container("exited", exit_code=1)], "STOPPED"),
            ([self.container("exited", exit_code=137), self.container("exited", exit_code=143), *completed], "STOPPED"),
            ([self.container("exited", service="setup", exit_code=1)], "STOPPED"),
            ([self.container("exited", health="unhealthy", exit_code=143)], "STOPPED"),
            ([stopped, running], "DEGRADED"),
            ([stopped, starting], "DEGRADED"),
            ([self.container(health="unhealthy"), starting], "DEGRADED"),
            ([self.container("exited", exit_code=1), running], "DEGRADED"),
            ([self.container("exited", service="setup", exit_code=1), running], "DEGRADED"),
            ([self.container("paused"), running], "DEGRADED"),
            ([self.container("restarting"), starting], "DEGRADED"),
            ([self.container("dead")], "STOPPED"),
            ([self.container("dead"), running], "DEGRADED"),
            ([self.container("paused")], "DEGRADED"),
            ([self.container("restarting")], "DEGRADED"),
            ([self.container("created")], "STARTING"),
            ([self.container("removing"), running], "UNKNOWN"),
            ([self.container(""), starting], "UNKNOWN"),
            ([self.container(health="unexpected")], "UNKNOWN"),
            ([self.container("removing"), self.container(health="unhealthy")], "DEGRADED"),
        ]
        for containers, expected in cases:
            for ordered in (containers, list(reversed(containers))):
                with self.subTest(containers=ordered, expected=expected):
                    self.assertEqual(self.ui.deployment_status(ordered), expected)


class CriblSummaryTests(CriblProduct, SummaryTests, unittest.TestCase):
    pass


class ElasticSummaryTests(ElasticProduct, SummaryTests, unittest.TestCase):
    pass


class SnapshotTests:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.dashboard = self.ui.Dashboard(self.directory / "uncreated")

    def saved_lab(self, name, project, offset=0):
        workdir = self.directory / name
        workdir.mkdir()
        self.mark_legacy_lab(workdir)
        (workdir / "VERSION").write_text(self.preview_version)
        (workdir / "stack-compose.yml").touch()
        (workdir / ".env").write_text(f"COMPOSE_PROJECT_NAME={project}\nPORT_OFFSET={offset}\n")
        self.dashboard.catalog.remember(str(workdir), str(workdir))
        return workdir

    def row(self, workdir, project, service=None, state="running", health="", exit_code=0):
        service = service or self.worker
        status = f"Exited ({exit_code}) 1 minute ago" if state == "exited" else f"Up 1 minute ({health})" if health else "Up 1 minute"
        return {"project": project, "workdir": str(workdir), "service": service, "container": {
            "ID": "a" * 12, "Names": f"{project}-{service}", "Image": self.image,
            "State": state, "Status": status, "Ports": "",
            "Labels": f"com.docker.compose.project={project},com.docker.compose.project.working_dir={workdir},com.docker.compose.service=wrong,private=hidden",
        }}

    def snapshot(self, rows):
        return patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "\n".join(json.dumps(row) for row in rows), ""))

    def test_one_snapshot_updates_each_entry_and_only_returns_selected_containers(self):
        first = self.saved_lab('first,com.docker.compose.service=setup', f"{self.project}_first")
        second = self.saved_lab("second", f"{self.project}_second", 2000)
        rows = [
            self.row(first, f"{self.project}_first", health="healthy"),
            self.row(first, f"{self.project}_first", "setup", "exited"),
            self.row(second, f"{self.project}_second", health="health: starting"),
            self.row(first, f"{self.project}_second", state="dead"),
            self.row(self.directory / "other", f"{self.project}_first", state="dead"),
            self.row(self.directory / "unrelated", "unrelated", state="dead"),
        ]
        for selected, expected in ((first, "UP"), (second, "STARTING")):
            self.dashboard.select({"workdir": str(selected)})
            with self.snapshot(rows) as run:
                result = self.dashboard.status()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][:5], ["docker", "ps", "-a", "--filter", "label=com.docker.compose.project"])
            self.assertIn('.Label "com.docker.compose.project.working_dir"', run.call_args.args[0][-1])
            self.assertEqual(result["deployment"]["runtimeStatus"], expected)
            self.assertEqual({entry["workdir"]: entry["runtimeStatus"] for entry in result["deployments"]},
                             {str(first): "UP", str(second): "STARTING"})
            self.assertTrue(all(item["workdir"] == str(selected) for item in result["containers"]))
            self.assertEqual(len(result["containers"]), 2 if selected == first else 1)
            self.assertNotIn("private", json.dumps(result))
            self.assertEqual(result["containers"][0]["service"], self.worker)

    def test_empty_existing_is_stopped_and_never_created_keeps_not_deployed(self):
        first = self.saved_lab("first", f"{self.project}_first")
        with self.snapshot([]):
            result = self.dashboard.status()
        self.assertIsNone(result["deployment"]["runtimeStatus"])
        self.assertEqual(result["deployments"][0]["runtimeStatus"], "STOPPED")
        self.assertEqual(result["deployments"][0]["workdir"], str(first))

    def test_fully_stopped_deployment_with_failed_exits_is_stopped_but_keeps_failure_details(self):
        workdir = self.saved_lab("stopped", f"{self.project}_stopped")
        self.dashboard.select({"workdir": str(workdir)})
        rows = [
            self.row(workdir, f"{self.project}_stopped", self.first_agent, "exited"),
            self.row(workdir, f"{self.project}_stopped", self.second_agent, "exited"),
            self.row(workdir, f"{self.project}_stopped", self.addon, "exited", exit_code=1),
            self.row(workdir, f"{self.project}_stopped", self.frontend, "exited"),
            *[self.row(workdir, f"{self.project}_stopped", service, "exited", exit_code=143) for service in (self.worker, self.second_worker, self.third_worker)],
            self.row(workdir, f"{self.project}_stopped", "setup", "exited"),
        ]
        with self.snapshot(rows):
            result = self.dashboard.status()
        self.assertEqual(result["deployment"]["runtimeStatus"], "STOPPED")
        self.assertEqual(result["deployments"][0]["runtimeStatus"], "STOPPED")
        self.assertEqual([item["status"] for item in result["containers"]], [row["container"]["Status"] for row in rows])

    def test_uncatalogued_selected_deployment_still_gets_live_status(self):
        workdir = self.dashboard.workdir
        row = self.row(workdir, self.dashboard.project())
        with self.snapshot([row]):
            result = self.dashboard.status()
        self.assertEqual(result["deployments"], [])
        self.assertEqual(result["deployment"]["runtimeStatus"], "UP")
        self.assertEqual(len(result["containers"]), 1)

    def test_docker_errors_and_malformed_snapshots_are_unknown_not_stopped(self):
        self.saved_lab("first", f"{self.project}_first")
        invalid_label = self.row(self.directory / "first", f"{self.project}_first")
        invalid_label["workdir"] = []
        outputs = [
            subprocess.CompletedProcess([], 1, "", "Docker unavailable"),
            subprocess.CompletedProcess([], 0, "{invalid json", ""),
            subprocess.CompletedProcess([], 0, json.dumps(invalid_label), ""),
            subprocess.CompletedProcess([], 0, '{"container":null}', ""),
        ]
        for field, value in [("State", []), ("State", {}), ("Names", None), ("ID", 1), ("Ports", [])]:
            invalid_container = self.row(self.directory / "first", f"{self.project}_first")
            invalid_container["container"][field] = value
            outputs.append(subprocess.CompletedProcess([], 0, json.dumps(invalid_container), ""))
        for output in outputs:
            with self.subTest(output=output), patch.object(subprocess, "run", return_value=output):
                result = self.dashboard.status()
            self.assertFalse(result["docker"]["available"])
            self.assertEqual(result["deployment"]["runtimeStatus"], "UNKNOWN")
            self.assertTrue(all(item["runtimeStatus"] == "UNKNOWN" for item in result["deployments"]))
            self.assertEqual(result["containers"], [])

    def test_bad_saved_identity_only_marks_that_entry_unknown(self):
        first = self.saved_lab("first", f"{self.project}_first")
        second = self.saved_lab("second", f"{self.project}_second", 2000)
        self.dashboard.select({"workdir": str(first)})
        (second / ".env").write_text("COMPOSE_PROJECT_NAME=changed\nPORT_OFFSET=2000\n")
        with self.snapshot([self.row(first, f"{self.project}_first"), self.row(second, f"{self.project}_second")]):
            result = self.dashboard.status()
        self.assertTrue(result["docker"]["available"])
        self.assertEqual(result["deployment"]["runtimeStatus"], "UP")
        self.assertEqual({entry["workdir"]: entry["runtimeStatus"] for entry in result["deployments"]},
                         {str(first): "UP", str(second): "UNKNOWN"})
        (first / ".env").write_text("COMPOSE_PROJECT_NAME=changed\nPORT_OFFSET=0\n")
        with self.snapshot([self.row(first, f"{self.project}_first")]):
            result = self.dashboard.status()
        self.assertFalse(result["docker"]["available"])
        self.assertEqual(result["deployment"]["runtimeStatus"], "UNKNOWN")
        self.assertEqual(result["containers"], [])


class CriblSnapshotTests(CriblProduct, SnapshotTests, unittest.TestCase):
    image = "cribl/cribl:4.15.0"
    frontend = "leader"
    second_worker = "worker2"
    third_worker = "worker3"
    first_agent = "edge1"
    second_agent = "edge2"

    def test_links_only_expose_running_accessible_loopback_uis(self):
        workdir = self.saved_lab("ui-links", "cribl_links")
        self.dashboard.select({"workdir": str(workdir)})
        cases = [
            ("cluster", "leader", "running", "127.0.0.1:19000->9000/tcp", "http://127.0.0.1:19000"),
            ("minimal", "stream", "running", "127.0.0.1:9000->9000/tcp, 127.0.0.1:9514->9514/tcp", "http://127.0.0.1:9000"),
            ("multi-instance", "stream2", "running", "127.0.0.1:9001->9000/tcp", "http://127.0.0.1:9001"),
            ("edge", "edge1", "running", "127.0.0.1:9420->9420/tcp", "http://127.0.0.1:9420"),
            ("cluster", "worker1", "running", "127.0.0.1:9010->9000/tcp", None),
            ("hybrid", "edge1", "running", "127.0.0.1:9420->9420/tcp", None),
            ("cluster", "leader", "exited", "127.0.0.1:9000->9000/tcp", None),
            ("cluster", "leader", "running", "remote.example:9000->9000/tcp", None),
            ("cluster", "leader", "running", "127.0.0.1:99999->9000/tcp", None),
        ]
        for setup, service, state, ports, expected in cases:
            with self.subTest(setup=setup, service=service, state=state, ports=ports):
                (workdir / "SETUP").write_text(setup)
                row = self.row(workdir, "cribl_links", service, state)
                row["container"]["Ports"] = ports
                with self.snapshot([row]):
                    result = self.dashboard.status()
                self.assertEqual(result["containers"][0]["criblUrl"], expected)
                self.assertEqual(result["criblUrl"], expected)


class ElasticSnapshotTests(ElasticProduct, SnapshotTests, unittest.TestCase):
    image = "elasticsearch:9.1.2"
    frontend = "kibana"
    second_worker = "es02"
    third_worker = "es03"
    first_agent = "metricbeat"
    second_agent = "filebeat"


if __name__ == "__main__":
    unittest.main()
