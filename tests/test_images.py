"""Local image inventory checks use fake Docker output. No images are changed."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment_labs.web import dashboard_page
from tests.products import CriblProduct, DashboardHTTP, ElasticProduct


class ImageTests:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dashboard = self.ui.Dashboard(Path(self.temp.name) / self.base)

    def result(self, stdout="", stderr="", returncode=0):
        return subprocess.CompletedProcess([], returncode, stdout, stderr)

    def test_inventory_keeps_all_lab_versions_and_deduplicates_tags(self):
        rows = [
            {"Repository": self.repository, "Tag": self.preview_version, "ID": "b" * 12, "Size": "32.1MB"},
            {"Repository": self.repository, "Tag": self.older_tag, "ID": "a" * 12, "Size": "30MB"},
            {"Repository": self.other_repository, "Tag": "<none>", "ID": "c" * 12, "Size": "12kB"},
            {"Repository": self.repository, "Tag": "latest", "ID": "b" * 12, "Size": "32.1MB"},
        ]
        output = "\n".join(json.dumps(row) for row in [*rows, rows[0]]) + "\n\n"
        with patch.object(subprocess, "run", return_value=self.result(output)) as run:
            inventory = self.dashboard.images()
        self.assertEqual(inventory, {
            "docker": {"available": True, "error": None},
            "images": [{"repository": row["Repository"], "tag": row["Tag"], "id": row["ID"], "size": row["Size"]}
                       for row in [rows[1], rows[0], rows[3], rows[2]]],
        })
        run.assert_called_once_with(["docker", "image", "ls", "--format", "{{json .}}"],
                                    capture_output=True, text=True, timeout=10, check=False)

    def test_empty_inventory_is_available(self):
        with patch.object(subprocess, "run", return_value=self.result("\n  \n")):
            self.assertEqual(self.dashboard.images(), {"docker": {"available": True, "error": None}, "images": []})

    def test_docker_failure_missing_command_and_timeout_are_reported(self):
        for result, message in [(self.result(stderr="Cannot connect to Docker", returncode=1), "Cannot connect"),
                                (self.result(returncode=1), "Docker is unavailable")]:
            with self.subTest(message=message), patch.object(subprocess, "run", return_value=result):
                inventory = self.dashboard.images()
                self.assertFalse(inventory["docker"]["available"])
                self.assertIn(message, inventory["docker"]["error"])
                self.assertEqual(inventory["images"], [])
        for error in [FileNotFoundError("docker not found"), subprocess.TimeoutExpired("docker", 10)]:
            with self.subTest(error=error), patch.object(subprocess, "run", side_effect=error):
                inventory = self.dashboard.images()
                self.assertFalse(inventory["docker"]["available"])
                self.assertTrue(inventory["docker"]["error"])
                self.assertEqual(inventory["images"], [])
        with patch.object(subprocess, "run", return_value=self.result(stderr="token=private-value", returncode=1)):
            self.assertNotIn("private-value", self.dashboard.images()["docker"]["error"])

    def test_malformed_output_rejects_partial_inventory_and_non_string_fields(self):
        row = {"Repository": self.repository, "Tag": self.preview_version, "ID": "a" * 12, "Size": "10MB"}
        malformed = ["not json", "null", "[]", json.dumps({key: value for key, value in row.items() if key != "Tag"})]
        malformed.extend(json.dumps({**row, key: value}) for key in row for value in [None, 1, [], {}])
        for output in malformed:
            with self.subTest(output=output), patch.object(subprocess, "run", return_value=self.result(json.dumps(row) + "\n" + output)):
                inventory = self.dashboard.images()
                self.assertFalse(inventory["docker"]["available"])
                self.assertTrue(inventory["docker"]["error"])
                self.assertEqual(inventory["images"], [])

    def test_inventory_includes_lab_dependencies_and_excludes_unrelated_images(self):
        rows = [{"Repository": repository, "Tag": "latest", "ID": "a" * 12, "Size": "10MB"}
                for repository in [*self.excluded, *self.included]]
        with patch.object(subprocess, "run", return_value=self.result("\n".join(map(json.dumps, rows)))):
            inventory = self.dashboard.images()
        self.assertEqual(inventory["docker"], {"available": True, "error": None})
        self.assertEqual([image["repository"] for image in inventory["images"]], sorted(self.included))
        with patch.object(subprocess, "run", return_value=self.result(json.dumps(rows[0]))):
            self.assertEqual(self.dashboard.images()["images"], [])


class CriblImageTests(CriblProduct, ImageTests, unittest.TestCase):
    included = ["cribl/cribl", "docker.io/cribl/cribl"]
    excluded = ["portainer/portainer-docker-extension", "cyber-range-lab", "cgr.dev/chainguard/nginx",
                "registry.local:5000/cribl/cribl", "unrelated/cribl", "<none>"]
    repository = "cribl/cribl"
    older_tag = "4.13.0"
    other_repository = "docker.io/cribl/cribl"


class ElasticImageTests(ElasticProduct, ImageTests, unittest.TestCase):
    included = [
        "docker.elastic.co/elasticsearch/elasticsearch", "docker.elastic.co/kibana/kibana",
        "docker.elastic.co/beats/metricbeat", "docker.elastic.co/beats/filebeat",
        "docker.elastic.co/beats/elastic-agent", "docker.elastic.co/beats/elastic-agent-complete",
        "docker.elastic.co/elastic-agent/elastic-agent-complete",
        "docker.elastic.co/enterprise-search/enterprise-search", "docker.elastic.co/apm/apm-server",
        "cgr.dev/chainguard/minio", "cgr.dev/chainguard/minio-client",
        "minio/minio", "minio/mc", "osixia/openldap",
    ]
    excluded = ["portainer/portainer-docker-extension", "cribl/cribl", "cyber-range-lab",
                "docker.elastic.co/unrelated/image", "cgr.dev/chainguard/nginx",
                "registry.local:5000/elasticsearch/elasticsearch", "unrelated/minio", "<none>"]
    repository = "docker.elastic.co/elasticsearch/elasticsearch"
    older_tag = "8.19.1"
    other_repository = "minio/mc"


class ImageHttpTests(DashboardHTTP):
    def test_api_returns_inventory_and_protects_local_access(self):
        inventory = {"docker": {"available": True, "error": None},
                     "images": [{"repository": "app", "tag": "1.0", "id": "a" * 12, "size": "10MB"}]}
        with patch.object(self.server.dashboards[self.product], "images", return_value=inventory) as images:
            for headers in [{"Host": "attacker.example"}, {"Origin": "https://attacker.example"}, {"Sec-Fetch-Site": "cross-site"}]:
                self.assertEqual(self.request("/api/images", headers=headers)[0], 403)
            images.assert_not_called()
            status, body, headers = self.request("/api/images")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), inventory)
            self.assertEqual(headers["Cache-Control"], "no-store")
            images.assert_called_once_with()

    def test_images_page_supports_direct_navigation_and_reload(self):
        status, body, headers = self.request("/images")
        self.assertEqual(status, 200)
        self.assertEqual(body, dashboard_page(self.product))
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")


class CriblImageHttpTests(CriblProduct, ImageHttpTests, unittest.TestCase):
    pass


class ElasticImageHttpTests(ElasticProduct, ImageHttpTests, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
