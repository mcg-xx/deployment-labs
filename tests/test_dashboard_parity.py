"""Shared Docker discovery, diagnostics and image receipt contracts."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deployment_labs import catalog
from deployment_labs.diagnostics import docker_diagnostic
from deployment_labs.files import read_image_receipt, write_image_receipt
from deployment_labs.web import product_module


class DashboardParityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        env = patch.dict(os.environ, {"HOME": temporary.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def lab(self, product, suffix, *, offset=100):
        directory = self.home / f"{product} lab {suffix}"
        directory.mkdir()
        (directory / "PRODUCT").write_text(product)
        (directory / "VERSION").write_text({"cribl": "4.19.2", "elastic": "9.4.0", "keycloak": "26.8.2"}[product])
        (directory / "stack-compose.yml").touch()
        project = f"{catalog.PROJECT_PREFIX[product]}_{suffix}"
        (directory / ".env").write_text(f"COMPOSE_PROJECT_NAME={project}\nPORT_OFFSET={offset}\n")
        return {"container": {"ID": "a" * 12, "State": "exited"}, "project": project,
                "workdir": str(directory), "service": {"cribl": "stream", "elastic": "es01", "keycloak": "keycloak"}[product]}

    def start(self, product, *labels):
        result = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, labels)), "")
        with patch.object(subprocess, "run", return_value=result):
            return product_module(product).Dashboard(workdir_env=f"{product.upper()}_WORKDIR")

    def test_only_matching_docker_and_disk_identities_are_automatically_recovered(self):
        labs = {name: self.lab(name, "existing", offset=index * 1000) for index, name in enumerate(catalog.BASE_PORTS)}
        for name, lab in labs.items():
            wrong = self.lab(name, "wrong")
            symlink = self.home / f"link-{name}"
            symlink.symlink_to(wrong["workdir"], target_is_directory=True)
            untrusted = [dict(wrong, project=lab["project"]), dict(wrong, workdir=str(symlink)),
                         dict(wrong, workdir="relative"), dict(wrong, workdir=str(self.home / "missing"))]
            dashboard = self.start(name, *untrusted, *labs.values(), lab)
            self.assertEqual(str(dashboard.workdir), lab["workdir"])
            self.assertEqual([row["workdir"] for row in dashboard.catalog.list()], [lab["workdir"]])

    def test_discovery_refuses_ambiguity_and_honors_explicit_choice(self):
        for name in catalog.BASE_PORTS:
            labs = self.lab(name, "first"), self.lab(name, "second", offset=200 if name == "cribl" else 2000)
            variable = f"{name.upper()}_WORKDIR"
            with self.assertRaisesRegex(ValueError, variable):
                self.start(name, *labs)
            with patch.dict(os.environ, {variable: labs[1]["workdir"]}):
                self.assertEqual(str(self.start(name, *labs).workdir), labs[1]["workdir"])

    def test_docker_errors_include_wsl_guidance_only_on_wsl(self):
        with patch("platform.release", return_value="6.8.0-generic"):
            self.assertEqual(docker_diagnostic("Docker unavailable."), "Docker unavailable.")
        with patch("platform.release", return_value="5.15.167.4-microsoft-standard-WSL2"):
            for name in catalog.BASE_PORTS:
                dashboard = product_module(name).Dashboard(self.home / name)
                with patch.object(subprocess, "run", side_effect=FileNotFoundError("docker")):
                    self.assertIn("WSL Integration", dashboard.containers(True)[0]["error"])
                    self.assertIn("WSL Integration", dashboard.images()["docker"]["error"])
                    with self.assertRaisesRegex(ValueError, "WSL Integration"):
                        catalog.docker_reservations()
                error = subprocess.CompletedProcess([], 1, "", "secret=should-not-be-shown")
                with patch.object(subprocess, "run", return_value=error):
                    message = dashboard.containers(True)[0]["error"]
                    self.assertIn("WSL Integration", message)
                    self.assertNotIn("should-not-be-shown", message)

    def test_receipts_ignore_tags_and_reject_malformed_or_linked_files(self):
        path = self.home / ".deployment-images"
        image = "sha256:" + "a" * 64
        for product in catalog.BASE_PORTS:
            write_image_receipt(path, [image, image])
            self.assertEqual(path.read_text(), image + "\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text(f"cribl/cribl:4.19.2\n{image}\n")
            if product == "keycloak":
                with self.assertRaises(ValueError):
                    read_image_receipt(path, product)
            else:
                self.assertEqual(read_image_receipt(path, product), {image})
            for bad in ("--all", "sha256:abcd", "tag with spaces", ""):
                path.write_text(bad + "\n")
                with self.assertRaises(ValueError):
                    read_image_receipt(path, product)
            linked = path.with_name(product)
            linked.symlink_to(path)
            with self.assertRaises(OSError):
                read_image_receipt(linked, product)
            linked.unlink()
            os.link(path, linked)
            with self.assertRaises(ValueError):
                read_image_receipt(path, product)
            linked.unlink()
