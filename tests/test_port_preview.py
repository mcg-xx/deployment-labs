"""Review the exact deployment and forwarding before starting any process."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from deployment_labs.catalog import BASE_PORTS
from tests.products import CriblProduct, ElasticProduct


class PortPreviewTests:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dashboard = self.ui.Dashboard(self.root / "lab")
        self.dashboard.containers = MagicMock(return_value=({"available": True}, []))
        self.dashboard.registry.versions = MagicMock(return_value={"versions": [self.preview_version, self.next_version]})
        self.dashboard.start_job = MagicMock(return_value={"job": {}})
        self.available = patch("deployment_labs.catalog.ports_available", return_value=True)
        self.probe = self.available.start()
        self.addCleanup(self.available.stop)
        self.request = {"version": self.preview_version, "features": ["stack"], "currentWorkdir": str(self.dashboard.workdir)}

    def test_preview_shows_exact_version_directory_and_ports_without_saving_or_starting(self):
        result = self.dashboard.preview_deployment(self.request)
        self.assertEqual(result["version"], self.preview_version)
        self.assertEqual(result["workdir"], str(self.root / f"lab_{self.preview_suffix}"))
        self.assertEqual(result["currentWorkdir"], self.request["currentWorkdir"])
        self.assertEqual({row["hostPort"] - result["portOffset"] for row in result["ports"]}, set(BASE_PORTS[self.product]))
        self.assertEqual([row["service"] for row in result["ports"] if row["enabled"]], self.services)
        self.assertEqual(self.dashboard.catalog.list(), [])
        self.assertIsNone(self.dashboard.catalog.get_selected())
        self.assertFalse(Path(result["workdir"]).exists())
        self.dashboard.start_job.assert_not_called()

    def test_confirm_reserves_exact_reviewed_ports_and_exposes_them_in_status(self):
        result = self.dashboard.preview_deployment(self.request)
        self.dashboard.deploy({**self.request, "portOffset": result["portOffset"]})
        saved = self.dashboard.catalog.get(result["workdir"])
        self.assertEqual(saved["port_offset"], result["portOffset"])
        self.assertEqual(self.dashboard.workdir, Path(result["workdir"]))
        self.assertEqual([row["hostPort"] for row in self.dashboard.status()["deployment"]["ports"]],
                         [row["hostPort"] for row in result["ports"]])
        self.dashboard.start_job.assert_called_once()

    def test_a_stopped_saved_lab_reserves_every_host_port_for_parallel_start(self):
        first = self.dashboard.preview_deployment(self.request)
        self.dashboard.catalog.reserve(first["workdir"], first["version"])
        second = self.dashboard.preview_deployment({**self.request, "version": self.next_version})
        self.assertFalse({row["hostPort"] for row in first["ports"]} & {row["hostPort"] for row in second["ports"]})
        self.assertEqual({row["containerPort"] for row in first["ports"]}, {row["containerPort"] for row in second["ports"]})

    def test_stale_review_fails_without_starting_or_changing_selection(self):
        first = self.dashboard.preview_deployment(self.request)
        self.dashboard.catalog.reserve(self.root / f"competing_{self.next_suffix}", self.next_version, expected_offset=first["portOffset"])
        with self.assertRaisesRegex(ValueError, "ports are no longer available"):
            self.dashboard.deploy({**self.request, "portOffset": first["portOffset"]})
        self.assertEqual(str(self.dashboard.workdir), self.request["currentWorkdir"])
        self.assertIsNone(self.dashboard.catalog.get(first["workdir"]))
        self.dashboard.start_job.assert_not_called()
        self.assertNotEqual(self.dashboard.preview_deployment(self.request)["portOffset"], first["portOffset"])

    def test_host_becoming_busy_and_invalid_offsets_block_confirmation(self):
        first = self.dashboard.preview_deployment(self.request)
        self.probe.return_value = False
        with self.assertRaisesRegex(ValueError, "ports are no longer available"):
            self.dashboard.deploy({**self.request, "portOffset": first["portOffset"]})
        for offset in [None, True, "0", -100, 42, 56100]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.dashboard.deploy({**self.request, "portOffset": offset})
        self.dashboard.start_job.assert_not_called()


class CriblPortPreviewTests(CriblProduct, PortPreviewTests, unittest.TestCase):
    services = ["Cribl Leader", "Worker 1 UI", "Worker 2 UI", "Syslog TCP (configure Source)",
                "HTTP Event Collector (configure Source)"]

    def test_topology_and_addon_mappings_use_real_container_ports(self):
        result = self.dashboard.preview_deployment({**self.request, "setup": "hybrid", "features": ["datagen"]})
        rows = {row["service"]: row for row in result["ports"]}
        self.assertEqual(rows["Worker 1 UI"]["containerPort"], 9000)
        self.assertEqual(rows["Edge 1 UI"]["containerPort"], 9420)
        for label in ["Cribl Leader", "Worker 1 UI", "Worker 2 UI", "Edge 1 UI", "Edge 2 UI", "Syslog TCP (configure Source)", "HTTP Event Collector (configure Source)"]:
            self.assertTrue(rows[label]["enabled"])
        self.assertFalse(rows["Secondary Cribl Stream"]["enabled"])
        self.assertFalse(rows["Worker 4 UI"]["enabled"])
        second = self.dashboard.preview_deployment({**self.request, "setup": "multi-instance"})
        rows = {row["service"]: row for row in second["ports"]}
        self.assertEqual(rows["Secondary Cribl Stream"]["containerPort"], 9000)
        self.assertTrue(rows["Secondary Cribl Stream"]["enabled"])
        self.assertFalse(rows["Worker 1 UI"]["enabled"])


class ElasticPortPreviewTests(ElasticProduct, PortPreviewTests, unittest.TestCase):
    services = ["Elasticsearch", "Kibana"]

    def test_topology_and_addon_mappings_use_real_container_ports(self):
        result = self.dashboard.preview_deployment({**self.request, "setup": "multi-cluster", "features": ["fleet", "snapshot"]})
        rows = {row["service"]: row for row in result["ports"]}
        self.assertEqual(rows["Secondary Elasticsearch"]["containerPort"], 9200)
        self.assertEqual(rows["Secondary transport"]["containerPort"], 9300)
        for label in ["Secondary Elasticsearch", "Secondary transport", "Fleet Server", "APM intake", "MinIO"]:
            self.assertTrue(rows[label]["enabled"])
        self.assertFalse(rows["Enterprise Search"]["enabled"])


if __name__ == "__main__":
    unittest.main()
