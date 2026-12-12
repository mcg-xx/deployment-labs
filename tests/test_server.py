"""Integration checks for one listener, lazy dashboards, and product-scoped actions."""

import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from deployment_labs import catalog
from deployment_labs.web import Server, product_module


class SharedServerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        env = patch.dict(os.environ, HOME=temporary.name, CRIBL_WORKDIR=str(self.home / "stream"),
                         ELASTIC_WORKDIR=str(self.home / "search"), WORKDIR=str(self.home / "ambiguous"))
        env.start()
        self.addCleanup(env.stop)
        self.server = Server(0)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def request(self, path, status=200, data=None, token="", headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            if data is None:
                connection.request("GET", path, headers=headers or {})
            else:
                connection.request("POST", path, json.dumps(data), {"Content-Type": "application/json",
                                   "X-CSRF-Token": token, **(headers or {})})
            response = connection.getresponse()
            body = response.read()
            self.assertEqual(response.status, status, (path, body[:300]))
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            if response.status == 308:
                return response.getheader("Location")
            if response.getheader("Content-Type").startswith("application/json"):
                return json.loads(body)
            return body
        finally:
            connection.close()

    def test_landing_and_static_files_do_not_start_either_dashboard(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.request("/", 403, headers={"Host": "invalid.local"})
        self.request("/chooser.css")
        home = self.request("/")
        self.assertIn(b'src="/deployment-labs.png"', home)
        self.assertIn(b'href="/favicon.png"', home)
        for path in ("/deployment-labs.png", "/favicon.png"):
            self.assertTrue(self.request(path).startswith(b"\x89PNG\r\n\x1a\n"))
        for name in catalog.BASE_PORTS:
            self.assertIn(f'href="/{name}/"'.encode(), home)
            self.assertEqual(self.request("/" + name, 308), f"/{name}/")
            page = self.request(f"/{name}/")
            self.assertIn(b'href="/">', page)
            self.assertIn(f'<title>{name.capitalize()} deployment lab</title>'.encode(), page)
            header = page.split(b"</header>")[0]
            self.assertIn(f'<strong>{name.capitalize()}</strong> deployment lab'.encode(), header)
            self.assertNotIn(b"manager", header)
            self.assertIn(b'src="/deployment-labs.png"', page)
            self.assertIn(b'href="/favicon.png"', page)
            self.assertIn(b'href="/dashboard.css"', page)
            self.assertLess(page.index(b'src="app.js"'), page.index(b'src="/dashboard.js"'))
            for control in ("notice-close", "monitor-job-close", "close-activity", "log-details", "architecture-retry",
                            "architecture-fit", "architecture-zoom", "architecture-viewport", "scenario-guide"):
                self.assertEqual(page.count(f'id="{control}"'.encode()), 1)
            self.assertIn(b"About this local lab", page)
            for path in ("ports", "images", "activity"):
                self.assertEqual(page, self.request(f"/{name}/{path}"))
            for path in ("styles.css", "app.js"):
                self.assertEqual(self.request(f"/{name}/{path}"), (product_module(name).UI / path).read_bytes())
        self.request("/cribl/icons/cribl.svg")
        self.request("/elastic/icons/elasticsearch.svg")
        self.assertIn(b"function renderJob()", self.request("/dashboard.js"))
        self.assertIn(b".architecture-viewport", self.request("/dashboard.css"))
        self.request("/dashboard.py", 404)
        for path in ("/api/config", "/unknown/", "/cribl/../elastic/api/config", "/elastic/%2e%2e/script.sh",
                     "/cribl/icons/kibana.svg", "/elastic/icons/cribl.svg", "/cribl/server.py"):
            self.request(path, 404)
        self.assertEqual(self.server.dashboards, {})
        self.assertFalse((self.home / ".config").exists())

    def test_all_presets_and_scenarios_have_accessible_local_vector_previews(self):
        for name in ("cribl", "elastic"):
            setups = product_module(name).SETUPS
            self.assertEqual(len({setup["id"] for setup in setups}), 14)
            self.assertEqual(sum("scenario" in setup for setup in setups), 8)
            for setup in setups:
                with self.subTest(product=name, setup=setup["id"]):
                    diagram = ElementTree.fromstring(self.request(f"/{name}/architectures/{setup['id']}.svg"))
                    self.assertTrue(diagram.get("viewBox"))
                    self.assertTrue(diagram.find("{*}title").text)
                    self.assertTrue(diagram.find("{*}desc").text)
                    self.assertIsNone(diagram.find(".//{*}image"))
                    self.assertIsNone(diagram.find(".//{*}script"))
            self.request(f"/{name}/architectures/unregistered.svg", 404)
        self.assertTrue(self.request("/cribl/architectures/cluster.png").startswith(b"\x89PNG"))
        self.assertEqual(self.server.dashboards, {})

    def test_original_entry_points_use_distinct_catalogs_when_loaded_in_one_process(self):
        for name in catalog.BASE_PORTS:
            spec = importlib.util.spec_from_file_location(name, product_module(name).UI / "server.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertIs(module.Catalog, product_module(name).Catalog)
            self.assertEqual(module.Dashboard(self.home / name).catalog.product, name)

    def test_scoped_tokens_workdirs_and_settings(self):
        cribl = self.request("/cribl/api/config")
        self.assertEqual(set(self.server.dashboards), {"cribl"})
        elastic = self.request("/elastic/api/config")
        self.assertEqual(cribl["workdir"], str(self.home / "stream"))
        self.assertEqual(elastic["workdir"], str(self.home / "search"))
        self.assertNotEqual(cribl["csrfToken"], elastic["csrfToken"])
        self.assertNotEqual(cribl["instanceId"], elastic["instanceId"])
        self.assertIn("hybrid", {setup["id"] for setup in cribl["setups"]})
        self.assertIn("multi-cluster", {setup["id"] for setup in elastic["setups"]})
        for owner, foreign, name in [(cribl, elastic, "cribl"), (elastic, cribl, "elastic")]:
            payload = {"exitMode": "stop", "workdir": owner["workdir"]}
            self.request(f"/{name}/api/settings", 403, payload, foreign["csrfToken"])
            self.request(f"/{name}/api/settings", 403, payload, owner["csrfToken"], {"Origin": "https://external.test"})
            self.request(f"/{name}/api/settings", data=payload, token=owner["csrfToken"])
            self.assertEqual(self.request(f"/{name}/api/config")["exitMode"], "stop")
            self.request(f"/{name}/api/settings", data={"exitMode": "keep"}, token=owner["csrfToken"])

    @patch.object(catalog, "docker_reservations", side_effect=lambda: (set(), set()))
    @patch.object(catalog, "ports_available", return_value=True)
    def test_port_review_and_confirmation_on_one_listener(self, probe, docker):
        configs = {name: self.request(f"/{name}/api/config") for name in ("elastic", "cribl")}
        dashboards = self.server.dashboards
        for dashboard in dashboards.values():
            dashboard.registry.versions = lambda *args, **kwargs: {"versions": ["9.1.2", "4.21.0"]}
            dashboard.containers = lambda **kwargs: ({"available": True}, [])
        def submit(name, endpoint, expected=200, **extra):
            config = configs[name]
            data = {"features": ["stack"], "version": "9.1.2" if name == "elastic" else "4.21.0",
                    "setup": "multi-cluster" if name == "elastic" else "multi-instance",
                    "currentWorkdir": config["workdir"], **extra}
            return self.request(f"/{name}/api/{endpoint}", expected, data, config["csrfToken"])

        elastic = submit("elastic", "deploy-preview")
        cribl = submit("cribl", "deploy-preview")
        self.assertEqual(elastic["portOffset"], cribl["portOffset"])
        with patch.object(dashboards["elastic"], "start_job", return_value={"job": {}}) as launch:
            submit("elastic", "deploy", 202, portOffset=elastic["portOffset"])
            self.assertEqual(launch.call_args.args[0][0][1][-1], "multi-cluster")
        with patch.object(dashboards["cribl"], "start_job", return_value={"job": {}}) as launch:
            error = submit("cribl", "deploy", 400, portOffset=cribl["portOffset"])
            self.assertIn("no longer available", error["error"])
            submit("cribl", "deploy", 400, portOffset=200)
            launch.assert_not_called()
            self.assertEqual(dashboards["cribl"].catalog.list(), [])
            cribl = submit("cribl", "deploy-preview")
            submit("cribl", "deploy", 202, portOffset=cribl["portOffset"])
            self.assertEqual(launch.call_args.args[0][0][1][-1], "multi-instance")
        elastic_ports = {row["hostPort"] for row in elastic["ports"]}
        self.assertIn(9201, elastic_ports)
        self.assertTrue(elastic_ports.isdisjoint(row["hostPort"] for row in cribl["ports"]))
        for name, preview in (("elastic", elastic), ("cribl", cribl)):
            status = self.request(f"/{name}/api/status")
            self.assertEqual([lab["workdir"] for lab in status["deployments"]], [preview["workdir"]])
            self.assertEqual({row["hostPort"] for row in status["deployment"]["ports"]},
                             catalog.host_ports(name, preview["portOffset"]))

    def test_browser_exit_cannot_interrupt_a_job_or_apply_another_products_cleanup(self):
        cribl = self.request("/cribl/api/config")
        self.request("/elastic/api/config")
        elastic = self.server.dashboards["elastic"]
        elastic.job = {"status": "running"}
        payload = {"exitMode": "keep", "workdir": cribl["workdir"]}
        self.request("/cribl/api/shutdown", 400, payload, cribl["csrfToken"])
        self.assertFalse(elastic.stopping.is_set())
        elastic.job = None
        elastic.exit_mode = "delete"
        self.request("/cribl/api/shutdown", 202, payload, cribl["csrfToken"])
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(elastic.exit_mode, "keep")
        self.assertTrue(all(d.stopping.is_set() for d in self.server.dashboards.values()))

    def test_dashboard_and_lab_ports_exclude_each_other_even_when_the_lab_is_stopped(self):
        adapter = product_module("elastic").Catalog()
        with socket.socket() as test:
            for offset in catalog.OFFSETS:
                try:
                    test.bind(("127.0.0.1", 9201 + offset))
                    break
                except OSError:
                    continue
            else:
                self.skipTest("No test port available")
            port = test.getsockname()[1]
        with Server(port), patch.object(catalog, "docker_reservations", return_value=(set(), set())):
            with self.assertRaisesRegex(ValueError, "no longer available"):
                adapter.reserve(self.home / "saved", "9.1.2", expected_offset=offset)
            self.assertEqual(adapter.list(), [])
        with patch.object(catalog, "docker_reservations", return_value=(set(), set())), \
             patch.object(catalog, "ports_available", return_value=True):
            adapter.reserve(self.home / "saved", "9.1.2", expected_offset=offset)
        with self.assertRaisesRegex(ValueError, "reserved by a saved Elastic"):
            Server(port)
        with socket.socket() as test:
            test.bind(("127.0.0.1", port))
