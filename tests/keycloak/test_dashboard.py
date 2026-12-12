"""Keycloak dashboard contract, HTTP boundaries and cross-product reservations."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from deployment_labs import catalog
from deployment_labs.keycloak.ui import server
from deployment_labs.web import product_module
from tests.products import DashboardHTTP


VERSION = "26.8.2"


class RegistryTests(unittest.TestCase):
    def test_only_stable_releases_from_supported_track(self):
        for version in ("26.4.0", "26.8.2", "26.12.17"):
            self.assertTrue(server.compatible(version, ["stack", "apps"]))
        for version in ("26.3.9", "26.4", "26.4.0-0", "26.8.1-rc", "27.0.0", "latest", None, "26.4.0\n"):
            self.assertFalse(server.compatible(version, ["stack"]))
        for arg in (["edge"], ["apps", 1], "apps", None):
            with self.assertRaises(ValueError):
                server.selected_features(arg)
        with self.assertRaises(ValueError):
            server.selected_features(["stack"], "cluster")

    def test_version_discovery_pagination_and_stale_results(self):
        pages = [json.dumps({"page": i, "tags": [{"name": t} for t in tags], "has_additional": i < 2})
                 for i, tags in enumerate([["26.4.2", "26.4.2-0", "26.4.10"], ["nightly", "26.8.1", "26.1.1"]], 1)]
        registry = server.Registry()
        with patch.object(server, "read_catalog", side_effect=pages) as fetch:
            for setup in server.SETUPS:
                result = registry.versions([], setup=setup["id"])
                self.assertEqual(result["versions"], ["26.8.1", "26.4.10", "26.4.2"])
            self.assertEqual(fetch.call_count, 2)
            self.assertIn("page=2", fetch.call_args.args[0])
        with patch.object(server, "read_catalog", side_effect=OSError("offline")):
            cached = registry.versions([], refresh=True)
            self.assertTrue(cached["stale"])
            self.assertEqual(cached["versions"], result["versions"])
            self.assertEqual(server.Registry().versions([])["versions"], [])

    def test_malformed_catalog_never_produces_release_options(self):
        for payload in ([], {}, {"page": 2, "tags": [], "has_additional": True},
                        {"page": 1, "tags": [{"name": None}], "has_additional": False},
                        {"page": 1, "tags": [{"name": "nightly"}], "has_additional": False}):
            with patch.object(server, "read_catalog", return_value=json.dumps(payload)), self.assertRaises(ValueError):
                server.fetch_tags(server.KEYCLOAK_IMAGE)


class DashboardTests(DashboardHTTP, unittest.TestCase):
    product = "keycloak"
    ui = server
    base = "identity"

    def setUp(self):
        self.dashboard = self.server.dashboards[self.product]
        self.workdir = self.dashboard.workdir
        self.auth = {"Content-Type": "application/json", "X-CSRF-Token": self.dashboard.csrf_token}

    def post(self, route, expected=200, **extra):
        payload = {"workdir": str(self.workdir), **extra}
        status, response, _ = self.request("/api/" + route, "POST", json.dumps(payload), self.auth)
        self.assertEqual(status, expected, response)
        return json.loads(response)

    def test_shared_dashboard_and_workflow_extension(self):
        page = self.request("/")[1]
        self.assertEqual(self.request("/workflows")[1], page)
        self.assertIn(b'href="workflows"', page)
        for id in ["flow-picker", "flow-launch", "copy-alice", "copy-bob", "event-list", "event-range", "event-source"]:
            self.assertEqual(page.count(f'id="{id}"'.encode()), 1)
        for url in ("/icons/keycloak.svg", "/icons/demo.svg", "/icons/reports.svg"):
            self.assertEqual(self.request(url)[0], 200)
        for url in ("/api/events", "/api/demo-password", "/workflows.html", "/../demo/app.py", "/icons/SOURCES.txt"):
            self.assertEqual(self.request(url)[0], 404)
        config = json.loads(self.request("/api/config")[1])
        self.assertEqual(set(config["workflows"]), {"sso", "saml", "oidc", "oauth2"})
        self.assertEqual(len(config["setups"]), 6)
        for setup in config["setups"]:
            svg = ElementTree.fromstring(self.request("/architectures/" + setup["id"] + ".svg")[1])
            self.assertTrue(svg.find("{*}title").text)
            self.assertTrue(svg.find("{*}desc").text)
            self.assertIsNone(svg.find(".//{*}script"))

    def test_protocol_actions_require_explicit_selection_and_csrf(self):
        for route in ["events", "demo-password"]:
            url = "/api/" + route
            for extra in [{"X-CSRF-Token": ""}, {"Origin": "http://127.0.0.1:8080"}, {"Sec-Fetch-Site": "cross-site"}]:
                self.assertEqual(self.request(url, "POST", "{}", {**self.auth, **extra})[0], 403)
            self.post(route, 400, account="alice", workdir="/other")
        self.post("events", 400)
        for invalid in ("admin", "LAB_SERVICE_SECRET", ["bob"], "../.env"):
            self.post("demo-password", 400, account=invalid)

    def test_credentials_are_available_only_by_explicit_post_for_the_selected_lab(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            self.workdir = workdir
            (workdir / "PRODUCT").write_text("keycloak")
            (workdir / ".env").write_text(
                "COMPOSE_PROJECT_NAME=keycloak_test\nPORT_OFFSET=100\nKC_BOOTSTRAP_ADMIN_PASSWORD=private-admin\n"
                "LAB_ALICE_PASSWORD=private-first\nLAB_BOB_PASSWORD=private-second\nLAB_SERVICE_SECRET=private-service\n")
            with patch.object(self.dashboard, "workdir", workdir), patch.object(self.dashboard, "containers", return_value=({"available": True}, [])):
                self.assertEqual(self.post("password"), {"password": "private-admin"})
                self.assertEqual(self.post("demo-password", account="alice"), {"password": "private-first"})
                self.assertEqual(self.post("demo-password", account="bob"), {"password": "private-second"})
                self.assertNotIn(b"private-", self.request("/api/config")[1])
                self.assertNotIn(b"private-", self.request("/api/status")[1])
                data = self.post("events", realm="master", containerId="b" * 12)
                self.assertEqual(data, {"workdir": str(workdir), "realm": "lab-8180", "events": []})
                path = workdir / ".env"
                path.rename(workdir / "saved")
                path.symlink_to(workdir / "saved")
                self.post("demo-password", 400, account="bob")

    def test_review_and_install_default_and_minimal_presets(self):
        with tempfile.TemporaryDirectory() as temporary, patch("deployment_labs.catalog.ports_available", return_value=True):
            dash = server.Dashboard(Path(temporary) / "lab")
            with patch.object(dash.registry, "versions", return_value={"versions": [VERSION]}), \
                 patch.object(dash, "start_job", return_value={}) as launch, \
                 patch.object(dash, "containers", return_value=({"available": True}, [])):
                for setup in server.SETUPS:
                    payload = {"version": VERSION, "features": [], "setup": setup["id"],
                               "workdir": str(Path(temporary) / setup["id"]), "create": True}
                    review = dash.preview_deployment(payload)
                    self.assertIsNone(dash.catalog.get(review["workdir"]))
                    self.assertEqual(review["ports"][1]["enabled"], setup["id"] != "minimal")
                    self.assertEqual({row["hostPort"] for row in review["ports"]},
                                     catalog.host_ports("keycloak", review["portOffset"]))
                    dash.deploy({**payload, "portOffset": review["portOffset"]})
                    commands = launch.call_args.args[0]
                    self.assertEqual([feature for feature, _ in commands], ["stack"])
                    self.assertEqual(commands[0][1][-1], VERSION if setup["id"] == "identity" else setup["id"])
                self.assertEqual([name for name, _ in dash.deployment_commands(VERSION, "minimal", ["stack", "apps"])],
                                 ["stack", "apps"])

    def test_minimal_lab_must_be_healthy_before_adding_apps(self):
        dashboard = self.dashboard
        container = {"service": "keycloak", "state": "running", "health": "starting"}
        with patch.object(dashboard, "containers", return_value=({"available": True}, [container])):
            for state, health in [("exited", ""), ("running", "starting"), ("running", "unhealthy")]:
                container.update(state=state, health=health)
                with self.assertRaisesRegex(ValueError, "Start Keycloak"):
                    dashboard.deployment_commands(VERSION, "minimal", ["apps"])
            container.update(state="running", health="healthy")
            commands = dashboard.deployment_commands(VERSION, "minimal", ["apps"])
            self.assertEqual(commands[0][1][-2:], ["apps", VERSION])

    def test_links_match_the_reviewed_loopback_mapping(self):
        entry = {"ports": server.deployment_ports(100, "identity", ["stack", "apps"])}
        containers = [{"service": service, "ports": ports, "state": state}
                      for service, ports, state in [
                          ("keycloak", "127.0.0.1:8180->8080/tcp", "running"),
                          ("demo", "127.0.0.1:8200->8000/tcp", "running"),
                          ("keycloak", "127.0.0.1:8180->8080/tcp", "exited"),
                          ("keycloak", "127.0.0.1:8080->8080/tcp", "running"),
                          ("demo", "0.0.0.0:8200->8000/tcp", "running"),
                          ("reports", "127.0.0.1:8200->8000/tcp", "running"),
                      ]]
        self.dashboard.add_service_links(entry, containers)
        self.assertEqual(entry["realm"], "lab-8180")
        self.assertEqual([c.get("serviceUrl") for c in containers],
                         ["http://127.0.0.1:8180/admin/", "http://127.0.0.1:8200/", None, None, None, None])


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for mock in (patch.dict(os.environ, HOME=tmp.name), patch.object(catalog, "docker_reservations", side_effect=lambda: (set(), set())),
                     patch.object(catalog, "ports_available", return_value=True)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_all_products_reserve_at_once_with_independent_selections(self):
        versions = {"cribl": "4.19.2", "elastic": "9.1.2", "keycloak": VERSION}
        def reserve(index):
            product = list(versions)[index % 3]
            lab = self.base / f"lab-{index}"
            adapter = product_module(product).Catalog()
            _, offset = adapter.reserve(lab, versions[product])
            return catalog.host_ports(product, offset)
        with ThreadPoolExecutor(max_workers=8) as pool:
            batches = list(pool.map(reserve, range(36)))
        self.assertEqual(len(set.union(*batches)), sum(map(len, batches)))
        for product in versions:
            self.assertEqual(len(product_module(product).Catalog().list()), 12)

    def test_keycloak_reservations_block_overlaps_even_when_stopped_or_minimal(self):
        adapter = server.Catalog()
        location = self.base / "keycloak"
        # The reserved demo port at offset 100 is Elastic APM's default.
        adapter.reserve(location, VERSION, 100)
        for product in ("cribl", "elastic"):
            db = product_module(product).Catalog()
            with self.assertRaisesRegex(ValueError, "Keycloak"):
                db.check_cleanup(location / "nested")
            with self.assertRaisesRegex(ValueError, "Keycloak"):
                db.select(location, location)
        elastic = product_module("elastic").Catalog()
        with self.assertRaisesRegex(ValueError, "no longer available"):
            elastic.reserve(self.base / "elastic", "9.4.0", 0)
        adapter.forget(location)
        elastic.reserve(self.base / "elastic", "9.4.0", 0)
        with self.assertRaisesRegex(ValueError, "no longer available"):
            adapter.reserve(location, VERSION, 100)
        with self.assertRaisesRegex(ValueError, "Elastic"):
            adapter.select(self.base / "elastic/subdir", self.base / "elastic")
