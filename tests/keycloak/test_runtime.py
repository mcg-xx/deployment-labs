"""Deployment generation and cleanup checks. The default suite starts no containers."""

from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deployment_labs import compose
from deployment_labs.keycloak.ui import runtime, topologies
from deployment_labs.keycloak.ui.deployments import Catalog
from deployment_labs.keycloak.ui.scenarios import WORKFLOWS


VERSION = "26.8.2"
IMAGE = "sha256:" + "f" * 64
CONTAINER = "1" * 12


class RealmTests(unittest.TestCase):
    def test_isolated_realm_and_exact_redirects(self):
        for offset in (0, 100, 55000):
            realm = topologies.realm_config(offset)
            origin = f"http://127.0.0.1:{8100 + offset}"
            self.assertEqual(realm["realm"], f"lab-{8080 + offset}")
            self.assertTrue(realm["eventsEnabled"])
            self.assertEqual(realm["eventsExpiration"], 86400)
            self.assertIn("jboss-logging", realm["eventsListeners"])
            self.assertTrue({"LOGIN_ERROR", "LOGIN", "CLIENT_LOGIN", "CODE_TO_TOKEN"}.issubset(realm["enabledEventTypes"]))
            clients = {client["clientId"]: client for client in realm["clients"]}
            self.assertEqual(set(clients), {c for workflow in WORKFLOWS.values() for c in workflow["clients"]})
            for name in ("lab-oidc", "lab-app-a", "lab-app-b"):
                client = clients[name]
                self.assertEqual(client["redirectUris"], [origin + "/callback/" + name])
                self.assertEqual(client["attributes"]["pkce.code.challenge.method"], "S256")
                self.assertTrue(client["publicClient"] and client["standardFlowEnabled"])
                self.assertFalse(client["implicitFlowEnabled"] or client["directAccessGrantsEnabled"])
                self.assertEqual(client["protocolMappers"][0]["config"]["included.custom.audience"], "reports-api")
            saml = clients["lab-saml"]
            self.assertEqual(saml["redirectUris"], [origin + "/saml/acs"])
            for key in ["saml.server.signature", "saml.assertion.signature", "saml.authnstatement"]:
                self.assertEqual(saml["attributes"][key], "true")
            service = clients["lab-service"]
            self.assertTrue(service["serviceAccountsEnabled"])
            self.assertFalse(service["standardFlowEnabled"] or service["publicClient"] or service["directAccessGrantsEnabled"])
            self.assertEqual(service["defaultClientScopes"], ["reports.read"])
            roles = {user["username"]: user["realmRoles"] for user in realm["users"]}
            self.assertEqual(roles["alice"], ["report-reader"])
            self.assertEqual(roles["bob"], ["report-reader", "report-publisher"])

    def test_compose_separates_credentials_and_binds_only_loopback(self):
        stack = topologies.build_stack(VERSION, 100)["services"]["keycloak"]
        self.assertEqual(stack["ports"], [topologies.binding(8180, 8080)])
        self.assertEqual(stack["image"], "quay.io/keycloak/keycloak:" + VERSION)
        self.assertIn("--import-realm", stack["command"])
        self.assertIn("--log-console-output=json", stack["command"])
        self.assertIn("--spi-events-listener--jboss-logging--success-level=info", stack["command"])
        services = topologies.build_apps(100)["services"]
        self.assertEqual(services["demo"]["ports"], [topologies.binding(8200, 8000)])
        self.assertNotIn("ports", services["reports"])
        self.assertEqual(services["reports"]["environment"], {"ISSUER": topologies.issuer(100)})
        self.assertNotIn("PASSWORD", json.dumps(services))
        self.assertEqual(services["demo"]["environment"]["ORIGIN"], "http://127.0.0.1:8200")
        for service in (stack, *services.values()):
            self.assertIn("healthcheck", service)
            for mapping in service.get("ports", []):
                self.assertEqual(mapping["host_ip"], "127.0.0.1")


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.catalog = Catalog.in_directory(self.base)
        self.workdir = self.base / "keycloak lab_2682"
        self.deployment = runtime.Deployment(self.workdir, self.catalog)
        self.commands = []

        def docker(command, **kwargs):
            self.commands.append(command)
            if command[:3] == ["docker", "ps", "-aq"]:
                return CONTAINER
            if command[:3] == ["docker", "inspect", "--format"]:
                return IMAGE if command[3] == "{{.Image}}" else str(self.workdir)
            if command[:2] == ["docker", "compose"]:
                self.assertTrue(set(topologies.CREDENTIALS).isdisjoint(kwargs["env"]))
            return ""

        stack = ExitStack()
        self.addCleanup(stack.close)
        for mock in (patch("deployment_labs.catalog.ports_available", return_value=True),
                     patch.dict(os.environ, {key: "host-value" for key in topologies.CREDENTIALS}),
                     patch.object(runtime, "run", side_effect=docker),
                     patch.object(compose, "compose_command", return_value=["docker", "compose"]),
                     patch.object(runtime, "wait_ready"), redirect_stdout(io.StringIO())):
            stack.enter_context(mock)

    def test_identity_stack_private_settings_and_compose_sequence(self):
        self.deployment.create(VERSION, "identity")
        self.assertEqual(self.workdir.stat().st_mode & 0o777, 0o700)
        for file in ("VERSION", "SETUP", "PRODUCT", ".env", "stack-compose.yml", "apps-compose.yml", ".deployment-images"):
            self.assertEqual((self.workdir / file).stat().st_mode & 0o777, 0o600)
        env = dict(line.split("=", 1) for line in (self.workdir / ".env").read_text().splitlines())
        secrets = {env[key] for key in topologies.CREDENTIALS}
        self.assertEqual(len(secrets), 4)
        self.assertNotIn("host-value", secrets)
        for path in self.workdir.rglob("*"):
            if path.is_file() and path.name != ".env":
                data = path.read_text()
                self.assertFalse(any(value in data for value in secrets))
        self.assertFalse((self.workdir / ".dashboard-incomplete").exists())
        self.assertEqual(self.catalog.get(self.workdir)["initialized"], 1)
        self.assertTrue(any("cp" in command and "./import" in command for command in self.commands))
        self.assertTrue(any("build" in command and "demo" in command for command in self.commands))
        self.assertEqual((self.workdir / ".deployment-images").read_text().strip(), IMAGE)
        self.assertEqual(runtime.wait_ready.call_count, 2)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.deployment.create(VERSION, "identity")

    def test_minimal_addon_never_replaces_realm_or_passwords(self):
        self.deployment.create(VERSION, "minimal")
        self.assertFalse((self.workdir / "apps-compose.yml").exists())
        files = [self.workdir / file for file in [".env", "import/lab-8080-realm.json", "stack-compose.yml"]]
        before = [path.read_bytes() for path in files]
        self.commands.clear()
        with self.assertRaises(ValueError):
            self.deployment.add_apps("26.4.0")
        self.deployment.add_apps(VERSION)
        self.assertTrue((self.workdir / "apps-compose.yml").exists())
        self.assertFalse(any("keycloak" in cmd for cmd in self.commands))
        self.assertEqual(before, [path.read_bytes() for path in files])
        self.commands.clear()
        self.deployment.add_apps(VERSION)
        self.assertFalse(self.commands)

    def test_unsupported_version_or_setup_stops_before_docker(self):
        for version, setup in (("25.0.0", "identity"), (VERSION, "cluster"), ("latest", "minimal")):
            with self.assertRaises(ValueError):
                self.deployment.create(version, setup)
        self.assertFalse(self.commands)
        self.assertFalse(self.workdir.exists())

    def test_failed_addon_cannot_be_mistaken_for_an_installed_component(self):
        self.deployment.create(VERSION, "minimal")
        runtime.wait_ready.side_effect = [None, RuntimeError("unavailable")]
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            self.deployment.add_apps(VERSION)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.deployment.add_apps(VERSION)
        self.assertTrue((self.workdir / ".dashboard-incomplete").is_file())

    def test_setup_failure_preserves_marker_and_reservation_for_cleanup(self):
        runtime.wait_ready.side_effect = RuntimeError("unavailable")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            self.deployment.create(VERSION, "saml")
        self.assertTrue((self.workdir / ".dashboard-incomplete").is_file())
        self.assertTrue(self.catalog.get(self.workdir)["project"])
        compose.cleanup(self.catalog, self.workdir, VERSION, False, runtime.run)
        self.assertFalse(self.workdir.exists())
        self.assertIsNone(self.catalog.get(self.workdir))

    def test_foreign_directory_or_project_cannot_redirect_cleanup(self):
        self.deployment.create(VERSION, "identity")
        self.commands.clear()
        copied = self.base / "duplicate"
        shutil.copytree(self.workdir, copied)
        with self.assertRaisesRegex(ValueError, "conflict"):
            compose.cleanup(self.catalog, copied, None, False, runtime.run)
        (self.workdir / "PRODUCT").write_text("cribl")
        with self.assertRaisesRegex(ValueError, "not a Keycloak"):
            compose.cleanup(self.catalog, self.workdir, None, False, runtime.run)
        self.assertFalse(self.commands)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose is unavailable")
    def test_generated_compose_files_validate_with_docker(self):
        self.deployment.create(VERSION, "sso")
        subprocess.run(["docker", "compose", "-f", "stack-compose.yml", "-f", "apps-compose.yml", "config", "--quiet"],
                       cwd=self.workdir, check=True, timeout=30)
