"""Directory selection and cleanup checks. Docker and deployments are mocked."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.products import CriblProduct, ElasticProduct


class WorkdirTests:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.dashboard = self.ui.Dashboard(self.directory / self.base)
        self.dashboard.containers = MagicMock(return_value=({"available": True}, []))
        self.dashboard.registry.versions = MagicMock(return_value={"versions": [self.version, self.next_version, self.first_collision, self.second_collision]})
        self.dashboard.start_job = MagicMock(return_value={"job": {}})
        available = patch("deployment_labs.catalog.ports_available", return_value=True)
        available.start()
        self.addCleanup(available.stop)

    def deploy(self, **data):
        return self.dashboard.deploy({"version": self.version, "features": ["stack"], **data})

    def existing(self, path=None, version=None):
        path = path or self.dashboard.workdir
        path.mkdir(parents=True)
        (path / "VERSION").write_text(version or self.version)
        (path / "stack-compose.yml").touch()
        self.mark_legacy_lab(path)
        saved = self.dashboard.catalog.get(path)
        if saved and saved["project"]:
            (path / ".env").write_text(f'COMPOSE_PROJECT_NAME={saved["project"]}\nPORT_OFFSET={saved["port_offset"]}\n')

    def test_default_and_custom_paths_suffix_once_and_follow_version_changes(self):
        self.deploy()
        self.assertEqual(self.dashboard.workdir, self.directory / f"{self.base}_{self.suffix}")
        self.deploy(version=self.next_version)
        self.assertEqual(self.dashboard.workdir, self.directory / f"{self.base}_{self.next_suffix}")
        for base in [str(self.directory / "my lab"), str(self.directory / f"my lab_{self.suffix}") + "/"]:
            with self.subTest(base=base):
                self.deploy(workdir=base)
                self.assertEqual(self.dashboard.workdir, self.directory / f"my lab_{self.suffix}")
                self.assertEqual(self.dashboard.config()["envPath"], str(self.directory / f"my lab_{self.suffix}/.env"))
                self.assertEqual(self.dashboard.deployment()["workdir"], str(self.dashboard.workdir))
        with patch.dict(os.environ, {"HOME": str(self.directory)}):
            self.deploy(workdir="~/another lab")
        self.assertEqual(self.dashboard.workdir, self.directory / f"another lab_{self.suffix}")

    def test_legacy_and_versioned_deployments_keep_exact_path_for_addons(self):
        self.existing()
        self.deploy(features=[self.extra])
        self.assertEqual(self.dashboard.workdir, self.directory / self.base)
        self.assertEqual(self.dashboard.start_job.call_args.args[0][0][0], self.extra)
        with self.assertRaisesRegex(ValueError, "keeps its directory"):
            self.deploy(workdir=str(self.directory / "moved"), features=[self.extra])
        self.dashboard.workdir = self.directory / f"my lab_{self.suffix}"
        self.dashboard.workdir_base = self.directory / "my lab"
        self.existing()
        (self.dashboard.workdir / ".env").write_text(f"COMPOSE_PROJECT_NAME={self.project}_second\nPORT_OFFSET=300\n")
        self.deploy(workdir=str(self.dashboard.workdir_base), features=[self.extra])
        self.assertEqual(self.dashboard.workdir.name, f"my lab_{self.suffix}")

    def test_exact_versioned_path_preserves_base_for_the_next_version(self):
        self.deploy(workdir=str(self.directory / f"my lab_{self.suffix}"))
        self.assertEqual(self.dashboard.workdir_base, self.directory / "my lab")
        self.existing()
        restored = self.ui.Dashboard(self.dashboard.workdir)
        self.assertEqual(restored.workdir_base, self.directory / "my lab")
        self.deploy(version=self.next_version, create=True)
        self.assertEqual(self.dashboard.workdir, self.directory / f"my lab_{self.next_suffix}")

    def test_invalid_paths_busy_jobs_and_existing_containers_cannot_switch_target(self):
        original = self.dashboard.workdir
        for value in [None, True, [], {}, "", " ", "/", "//", ".", "../lab", "relative", str(Path.home()), str(self.ui.ROOT), str(self.ui.ROOT.parent), "/tmp/lab\nwrong", "/tmp/lab\0wrong"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.deploy(workdir=value)
        alias = self.directory / "home-alias"
        alias.symlink_to(Path.home(), target_is_directory=True)
        with self.assertRaises(ValueError):
            self.deploy(workdir=str(alias))
        self.dashboard.job = {"status": "running"}
        with self.assertRaisesRegex(ValueError, "already running"):
            self.deploy(workdir=str(self.directory / "changed"))
        self.dashboard.job = None
        self.dashboard.containers.return_value = ({"available": True}, [{"id": "a" * 12}])
        with self.assertRaisesRegex(ValueError, "containers already exist"):
            self.deploy(workdir=str(self.directory / "changed"))
        self.assertEqual(self.dashboard.workdir, original)
        self.dashboard.start_job.assert_not_called()

    def test_selection_is_saved_before_launch_and_restored_after_restart_even_if_partial(self):
        self.dashboard.catalog = self.ui.Catalog(self.directory / f".config/{self.product}-deployment-lab/deployments.sqlite3")
        base = self.directory / "custom lab"
        self.deploy(workdir=str(base))
        saved = self.dashboard.catalog.get_selected()
        self.assertEqual(saved["workdir"], str(base) + f"_{self.suffix}")
        self.assertEqual(saved["workdirBase"], str(base))
        self.assertTrue(saved["project"].startswith(f"{self.project}_{self.suffix}_"))
        self.assertIsInstance(saved["port_offset"], int)
        self.assertEqual(self.dashboard.catalog.path.stat().st_mode & 0o777, 0o600)
        self.dashboard.workdir.mkdir()
        (self.dashboard.workdir / "notes").write_text("partial setup")
        environment = dict(os.environ)
        environment.pop("WORKDIR", None)
        with patch.dict(os.environ, environment, clear=True), patch.object(self.ui.Path, "home", return_value=self.directory):
            restarted = self.ui.Dashboard()
        self.assertEqual(restarted.workdir, self.dashboard.workdir)
        self.assertEqual(restarted.workdir_base, base)
        self.assertTrue(restarted.deployment()["incomplete"])
        self.assertEqual(restarted.exit_mode, "keep")
        with patch.dict(os.environ, {"WORKDIR": str(base)}), patch.object(self.ui.Path, "home", return_value=self.directory):
            restarted = self.ui.Dashboard()
        self.assertEqual(restarted.workdir, self.dashboard.workdir)
        with patch.dict(os.environ, {"WORKDIR": str(self.directory / f"explicit_{self.next_suffix}")}), patch.object(self.ui.Path, "home", return_value=self.directory):
            explicit = self.ui.Dashboard()
        self.assertEqual(explicit.workdir.name, f"explicit_{self.next_suffix}")

    def test_save_failure_and_registry_failure_do_not_switch_cleanup_target_or_launch(self):
        original = self.dashboard.workdir
        self.dashboard.catalog = self.ui.Catalog(self.directory / "not-a-directory/deployments.sqlite3")
        self.dashboard.catalog.path.parent.write_text("keep")
        with self.assertRaisesRegex(ValueError, "Could not save"):
            self.deploy(workdir=str(self.directory / "custom"))
        self.assertEqual(self.dashboard.workdir, original)
        self.dashboard.registry.versions.return_value = {"versions": []}
        with self.assertRaisesRegex(ValueError, "not available"):
            self.deploy(workdir=str(self.directory / "custom"))
        self.assertEqual(self.dashboard.workdir, original)
        self.dashboard.start_job.assert_not_called()

    def test_replaced_directory_symlinks_are_rejected_on_restart_and_cleanup(self):
        self.dashboard.catalog = self.ui.Catalog(self.directory / f".config/{self.product}-deployment-lab/deployments.sqlite3")
        self.deploy(workdir=str(self.directory / "lab"))
        unrelated = self.directory / "important"
        unrelated.mkdir()
        (unrelated / "keep").touch()
        self.dashboard.workdir.symlink_to(unrelated, target_is_directory=True)
        environment = dict(os.environ, HOME=str(self.directory))
        environment.pop("WORKDIR", None)
        with patch.dict(os.environ, environment, clear=True), self.assertRaisesRegex(ValueError, "Cannot restore"):
            self.ui.Dashboard()
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            self.dashboard.action({"action": "delete", "confirmation": "DELETE"})
        with self.assertRaisesRegex(RuntimeError, "Refusing"):
            self.dashboard.cleanup_deployment()
        self.assertTrue((unrelated / "keep").exists())

    def test_job_and_both_cleanup_routes_pass_exact_workdir_to_script(self):
        self.deploy(workdir=str(self.directory / "custom lab"))
        exact = str(self.directory / f"custom lab_{self.suffix}")
        for action in ["stack", "delete", "delete-images"]:
            with self.subTest(action=action):
                process = MagicMock()
                process.__enter__.return_value = process
                process.stdout = io.StringIO("")
                process.wait.return_value = 0
                self.dashboard.job = {"status": "running", "logs": []}
                if action == "stack":
                    commands = [("stack", ["bash", str(self.ui.ROOT / "script.sh"), "stack", self.version])]
                else:
                    self.dashboard.job = None
                    self.dashboard.action({"action": action, "confirmation": "DELETE"})
                    commands = self.dashboard.start_job.call_args.args[0]
                    self.dashboard.job = {"status": "running", "logs": []}
                with patch.object(subprocess, "Popen", return_value=process) as popen:
                    self.dashboard.run_job(commands)
                self.assertEqual(popen.call_args.kwargs["env"]["WORKDIR"], exact)
                self.assertEqual(self.dashboard.job["status"], "succeeded")
        for images in [False, True]:
            process.communicate.return_value = ("", "")
            process.returncode = 0
            with patch.object(subprocess, "Popen", return_value=process) as popen:
                self.dashboard.cleanup_deployment(images)
            self.assertEqual(popen.call_args.kwargs["env"]["WORKDIR"], exact)

    def test_stale_deletion_confirmation_cannot_target_a_different_directory(self):
        self.deploy(workdir=str(self.directory / "current"))
        self.dashboard.start_job.reset_mock()
        for mode in ["delete", "delete-images"]:
            stale = {"confirmation": "DELETE", "workdir": str(self.directory / f"previous_{self.suffix}")}
            with self.assertRaisesRegex(ValueError, "directory changed"):
                self.dashboard.action({"action": mode, **stale})
            with self.assertRaisesRegex(ValueError, "directory changed"):
                self.dashboard.settings({"exitMode": mode, **stale})
        self.assertEqual(self.dashboard.exit_mode, "keep")
        self.dashboard.start_job.assert_not_called()

    def test_unrelated_existing_target_and_version_collision_are_not_adopted(self):
        original = self.dashboard.workdir
        target = self.directory / f"unrelated_{self.suffix}"
        target.mkdir()
        sentinel = target / "notes"
        sentinel.write_text("keep")
        with self.assertRaisesRegex(ValueError, "already exists and is incomplete"):
            self.deploy(workdir=str(self.directory / "unrelated"))
        self.assertEqual(self.dashboard.workdir, original)
        self.assertEqual(sentinel.read_text(), "keep")
        self.existing(self.directory / f"{self.base}_{self.collision_suffix}", self.first_collision)
        with self.assertRaisesRegex(ValueError, "different"):
            self.deploy(version=self.second_collision)
        self.assertEqual(self.dashboard.workdir, original)
        self.dashboard.start_job.assert_not_called()


class CriblWorkdirTests(CriblProduct, WorkdirTests, unittest.TestCase):
    collision_suffix = "4112"
    first_collision = "4.1.12"
    second_collision = "4.11.2"

    def test_cli_deployment_is_discovered_from_compose_working_directory(self):
        target = self.directory / "cribl-lab_4152"
        self.existing(target)
        (target / ".env").write_text("COMPOSE_PROJECT_NAME=cribl_existing\nPORT_OFFSET=100\n")
        record = {"container": {"ID": "a" * 12, "State": "exited"}, "project": "cribl_existing", "workdir": str(target), "service": "stream"}
        environment = dict(os.environ, HOME=str(self.directory))
        environment.pop("WORKDIR", None)
        with patch.dict(os.environ, environment, clear=True), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(record), "")) as run:
            dashboard = self.ui.Dashboard()
            self.assertEqual(run.call_args.args[0][:3], ["docker", "ps", "-a"])
            self.assertEqual(dashboard.catalog.get(target)["project"], "cribl_existing")
            run.reset_mock()
            self.assertEqual(self.ui.Dashboard().workdir, target)
            run.assert_not_called()
        self.assertEqual(dashboard.workdir, target)
        self.assertEqual(dashboard.workdir_base, self.directory / "cribl-lab")
        self.assertEqual(dashboard.deployment()["version"], "4.15.2")


class ElasticWorkdirTests(ElasticProduct, WorkdirTests, unittest.TestCase):
    collision_suffix = "9112"
    first_collision = "9.1.12"
    second_collision = "9.11.2"

    def test_cli_deployment_is_discovered_from_compose_working_directory(self):
        target = self.directory / "elasticstack_912"
        self.existing(target)
        environment = dict(os.environ, HOME=str(self.directory))
        environment.pop("WORKDIR", None)
        record = {"container": {"ID": "a" * 12, "State": "exited"}, "project": "es", "workdir": str(target), "service": "es01"}
        with patch.dict(os.environ, environment, clear=True), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(record), "")):
            dashboard = self.ui.Dashboard()
        self.assertEqual(dashboard.workdir, target)
        self.assertEqual(dashboard.workdir_base, self.directory / "elasticstack")
        self.assertEqual(dashboard.deployment()["version"], "9.1.2")


if __name__ == "__main__":
    unittest.main()
