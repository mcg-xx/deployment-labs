#!/usr/bin/env python3
"""Deployment summaries use one mocked Docker snapshot; no containers are changed."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deployment_labs.elastic.ui import server as ui


def container(state="running", health="", service="es01", exit_code=0):
    return {"state": state, "health": health, "service": service,
            "status": f"Exited ({exit_code}) 1 minute ago" if state == "exited" else "Up 1 minute"}


class SummaryTests(unittest.TestCase):
    def test_combinations_and_precedence_are_independent_of_container_order(self):
        running = container()
        starting = container(health="starting")
        stopped = container("exited")
        completed = [container("exited", service=service) for service in ui.ONE_SHOT_SERVICES]
        cases = [
            ([], "STOPPED"),
            ([running], "UP"),
            ([running, container(health="healthy"), *completed], "UP"),
            (completed, "STOPPED"),
            ([starting, running, *completed], "STARTING"),
            ([container("created"), running], "STARTING"),
            ([container(service="setup"), running], "STARTING"),
            ([stopped, *completed], "STOPPED"),
            ([container("exited", exit_code=1)], "STOPPED"),
            ([container("exited", exit_code=137), container("exited", exit_code=143), *completed], "STOPPED"),
            ([container("exited", service="setup", exit_code=1)], "STOPPED"),
            ([container("exited", health="unhealthy", exit_code=143)], "STOPPED"),
            ([stopped, running], "DEGRADED"),
            ([stopped, starting], "DEGRADED"),
            ([container(health="unhealthy"), starting], "DEGRADED"),
            ([container("exited", exit_code=1), running], "DEGRADED"),
            ([container("exited", service="setup", exit_code=1), running], "DEGRADED"),
            ([container("paused"), running], "DEGRADED"),
            ([container("restarting"), starting], "DEGRADED"),
            ([container("dead")], "STOPPED"),
            ([container("dead"), running], "DEGRADED"),
            ([container("paused")], "DEGRADED"),
            ([container("restarting")], "DEGRADED"),
            ([container("created")], "STARTING"),
            ([container("removing"), running], "UNKNOWN"),
            ([container(""), starting], "UNKNOWN"),
            ([container(health="unexpected")], "UNKNOWN"),
            ([container("removing"), container(health="unhealthy")], "DEGRADED"),
        ]
        for containers, expected in cases:
            for ordered in (containers, list(reversed(containers))):
                with self.subTest(containers=ordered, expected=expected):
                    self.assertEqual(ui.deployment_status(ordered), expected)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.dashboard = ui.Dashboard(self.directory / "uncreated")

    def saved_lab(self, name, project, offset=0):
        workdir = self.directory / name
        workdir.mkdir()
        (workdir / "VERSION").write_text("9.1.2")
        (workdir / "stack-compose.yml").touch()
        (workdir / ".env").write_text(f"COMPOSE_PROJECT_NAME={project}\nPORT_OFFSET={offset}\n")
        self.dashboard.catalog.remember(str(workdir), str(workdir))
        return workdir

    def row(self, workdir, project, service="es01", state="running", health="", exit_code=0):
        status = f"Exited ({exit_code}) 1 minute ago" if state == "exited" else f"Up 1 minute ({health})" if health else "Up 1 minute"
        return {"project": project, "workdir": str(workdir), "service": service, "container": {
            "ID": "a" * 12, "Names": f"{project}-{service}", "Image": "elasticsearch:9.1.2",
            "State": state, "Status": status, "Ports": "",
            "Labels": f"com.docker.compose.project={project},com.docker.compose.project.working_dir={workdir},com.docker.compose.service=wrong,private=hidden",
        }}

    def snapshot(self, rows):
        return patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "\n".join(json.dumps(row) for row in rows), ""))

    def test_one_snapshot_updates_each_entry_and_only_returns_selected_containers(self):
        first = self.saved_lab('first,com.docker.compose.service=setup', "es_first")
        second = self.saved_lab("second", "es_second", 2000)
        rows = [
            self.row(first, "es_first", health="healthy"),
            self.row(first, "es_first", "setup", "exited"),
            self.row(second, "es_second", health="health: starting"),
            self.row(first, "es_second", state="dead"),
            self.row(self.directory / "other", "es_first", state="dead"),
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
            self.assertEqual(result["containers"][0]["service"], "es01")

    def test_empty_existing_is_stopped_and_never_created_keeps_not_deployed(self):
        first = self.saved_lab("first", "es_first")
        with self.snapshot([]):
            result = self.dashboard.status()
        self.assertIsNone(result["deployment"]["runtimeStatus"])
        self.assertEqual(result["deployments"][0]["runtimeStatus"], "STOPPED")
        self.assertEqual(result["deployments"][0]["workdir"], str(first))

    def test_fully_stopped_deployment_with_failed_exits_is_stopped_but_keeps_failure_details(self):
        workdir = self.saved_lab("stopped", "es_stopped")
        self.dashboard.select({"workdir": str(workdir)})
        rows = [
            self.row(workdir, "es_stopped", "metricbeat", "exited"),
            self.row(workdir, "es_stopped", "filebeat", "exited"),
            self.row(workdir, "es_stopped", "fleet", "exited", exit_code=1),
            self.row(workdir, "es_stopped", "kibana", "exited"),
            *[self.row(workdir, "es_stopped", service, "exited", exit_code=143) for service in ("es01", "es02", "es03")],
            self.row(workdir, "es_stopped", "setup", "exited"),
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
        self.saved_lab("first", "es_first")
        invalid_label = self.row(self.directory / "first", "es_first")
        invalid_label["workdir"] = []
        outputs = [
            subprocess.CompletedProcess([], 1, "", "Docker unavailable"),
            subprocess.CompletedProcess([], 0, "{invalid json", ""),
            subprocess.CompletedProcess([], 0, json.dumps(invalid_label), ""),
            subprocess.CompletedProcess([], 0, '{"container":null}', ""),
        ]
        for field, value in [("State", []), ("State", {}), ("Names", None), ("ID", 1), ("Ports", [])]:
            invalid_container = self.row(self.directory / "first", "es_first")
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
        first = self.saved_lab("first", "es_first")
        second = self.saved_lab("second", "es_second", 2000)
        self.dashboard.select({"workdir": str(first)})
        (second / ".env").write_text("COMPOSE_PROJECT_NAME=changed\nPORT_OFFSET=2000\n")
        with self.snapshot([self.row(first, "es_first"), self.row(second, "es_second")]):
            result = self.dashboard.status()
        self.assertTrue(result["docker"]["available"])
        self.assertEqual(result["deployment"]["runtimeStatus"], "UP")
        self.assertEqual({entry["workdir"]: entry["runtimeStatus"] for entry in result["deployments"]},
                         {str(first): "UP", str(second): "UNKNOWN"})
        (first / ".env").write_text("COMPOSE_PROJECT_NAME=changed\nPORT_OFFSET=0\n")
        with self.snapshot([self.row(first, "es_first")]):
            result = self.dashboard.status()
        self.assertFalse(result["docker"]["available"])
        self.assertEqual(result["deployment"]["runtimeStatus"], "UNKNOWN")
        self.assertEqual(result["containers"], [])


if __name__ == "__main__":
    unittest.main()
