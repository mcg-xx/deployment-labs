"""Both product adapters use the same allocation rules, including from the CLI."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from deployment_labs import catalog

from deployment_labs.cribl.ui.deployments import Catalog as Cribl
from deployment_labs.elastic.ui.deployments import Catalog as Elastic

ROOT = Path(__file__).resolve().parents[1]


class SharedPortsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        for mock in (patch.dict(os.environ, HOME=str(self.home)),
                     patch.object(catalog, "docker_reservations", side_effect=lambda: (set(), set())),
                     patch.object(catalog, "ports_available", return_value=True)):
            mock.start()
            self.addCleanup(mock.stop)
        self.cribl = Cribl()
        self.elastic = Elastic()

    def test_elastic_9201_and_optional_ports_stay_reserved_until_removal(self):
        lab = self.home / "elastic_912"
        self.elastic.reserve(lab, "9.1.2", expected_offset=0)
        self.elastic.select(lab, self.home / "elastic")
        self.assertIn(9201, catalog.host_ports("cribl", 200))
        for offset in (0, 200, 300):
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "no longer available"):
                Cribl().reserve(self.home / "stream", "4.19.2", expected_offset=offset)
        self.assertEqual(self.cribl.list(), [])
        for i in range(5):
            _, offset = self.cribl.reserve(self.home / f"stream{i}", "4.19.2")
            ports = catalog.host_ports("cribl", offset)
            self.assertNotIn(9201, ports)
            self.assertTrue(ports.isdisjoint(catalog.host_ports("elastic", 0)))
        self.assertEqual(Elastic().get_selected()["workdir"], str(lab))
        self.assertIsNone(self.cribl.get_selected())
        self.cribl.forget(lab)
        self.assertIsNotNone(self.elastic.get(lab))
        self.elastic.forget(lab)
        self.assertEqual(self.cribl.reserve(self.home / "replacement", "4.19.2")[1], 0)

    def test_stale_review_fails_in_both_directions(self):
        for first, second in [(self.cribl, self.elastic), (self.elastic, self.cribl)]:
            with self.subTest(first=first.product):
                pending, other = self.home / "pending", self.home / "other"
                _, reviewed = first.preview(pending, "9.1.2")
                self.assertEqual(first.list(), [])
                self.assertEqual(second.reserve(other, "9.1.2")[1], reviewed)
                with self.assertRaisesRegex(ValueError, "no longer available"):
                    first.reserve(pending, "9.1.2", expected_offset=reviewed)
                self.assertIsNone(first.get(pending))
                _, offset = first.preview(pending, "9.1.2")
                self.assertTrue(catalog.host_ports(first.product, offset).isdisjoint(
                    catalog.host_ports(second.product, reviewed)))
                second.forget(other)

    def test_parallel_creations_serialize_across_products(self):
        def create(index):
            product = Cribl() if index % 2 else Elastic()
            _, offset = product.reserve(self.home / f"lab{index}", "9.1.2")
            return catalog.host_ports(product.product, offset)

        with ThreadPoolExecutor(max_workers=8) as pool:
            batches = list(pool.map(create, range(16)))
        self.assertEqual(len(set.union(*batches)), sum(map(len, batches)))
        self.assertEqual(len(self.cribl.list()), 8)
        self.assertEqual(len(self.elastic.list()), 8)

    def test_foreign_directories_and_nested_deployments_are_rejected(self):
        lab = self.home / "parent" / "lab"
        self.cribl.reserve(lab, "4.19.2")
        for path in (lab, lab / "other", lab.parent):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.elastic.select(path, path)
                with self.assertRaises(ValueError):
                    self.elastic.check_cleanup(path)
        self.assertEqual(self.elastic.list(), [])

    def test_legacy_elastic_files_count_before_elastic_is_opened(self):
        legacy = self.home / "elasticstack"
        legacy.mkdir()
        (legacy / "VERSION").write_text("9.1.2")
        (legacy / "stack-compose.yml").touch()
        self.assertEqual(self.cribl.preview(self.home / "stream", "4.19.2")[1], 100)
        self.assertEqual(self.elastic.list(), [])
        self.assertEqual(self.cribl.list(), [])

    def test_preexisting_overlaps_can_be_selected_and_removed_but_not_started(self):
        # Simulate the independent allocators used by earlier releases.
        for product, adapter in [(self.cribl, Cribl), (self.elastic, Elastic)]:
            lab = self.home / product.product
            adapter(product.path).reserve(lab, "9.1.2", expected_offset=0)
        for product in (self.cribl, self.elastic):
            lab = self.home / product.product
            product.select(lab, lab)
            product.check_cleanup(lab)
            with self.assertRaisesRegex(ValueError, "9000"):
                product.check_activation(lab)
        self.elastic.forget(self.home / "elastic")
        self.cribl.check_activation(self.home / "cribl")

    def test_cli_helpers_share_reservations_in_separate_processes(self):
        docker = self.home / "docker"
        docker.write_text('#!/bin/sh\n[ "$1" = ps ]\n')
        docker.chmod(0o700)
        env = dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"])

        def allocate(name):
            helper = ROOT / f"deployment_labs/{name}/ui/deployments.py"
            result = subprocess.run([sys.executable, str(helper), "create-config", str(self.home / name), "9.1.2"],
                                    env=env, text=True, capture_output=True, timeout=15, check=True)
            project, offset = result.stdout.split()
            self.assertTrue(project.startswith(catalog.PROJECT_PREFIX[name] + "_"))
            return catalog.host_ports(name, int(offset))

        with ThreadPoolExecutor(max_workers=2) as pool:
            cribl, elastic = pool.map(allocate, ["cribl", "elastic"])
        self.assertTrue(cribl.isdisjoint(elastic))
        self.assertEqual(len(self.cribl.list()), 1)
        self.assertEqual(len(self.elastic.list()), 1)

    def test_elastic_cannot_adopt_or_clean_up_an_unregistered_cribl_lab(self):
        lab = self.home / "stream"
        lab.mkdir()
        (lab / "PRODUCT").write_text("cribl\n")
        (lab / ".env").write_text("COMPOSE_PROJECT_NAME=cribl_old\nPORT_OFFSET=0\n")
        with self.assertRaisesRegex(ValueError, "Elastic lab"):
            self.elastic.remember(lab, lab)
        docker = self.home / "docker"
        docker.write_text('#!/bin/sh\ntouch "$HOME/docker-called"\nexit 1\n')
        docker.chmod(0o700)
        env = dict(os.environ, WORKDIR=str(lab), TERM="dumb", PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        result = subprocess.run(["bash", str(ROOT / "deployment_labs/elastic/script.sh"), "cleanup"],
                                env=env, text=True, capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Elastic lab", result.stderr)
        self.assertTrue((lab / ".env").is_file())
        self.assertFalse((self.home / "docker-called").exists())

    def test_existing_directory_cannot_import_the_other_products_project_or_ports(self):
        project, _ = self.cribl.reserve(self.home / "stream", "4.21.0", expected_offset=200)
        lab = self.home / "search"
        lab.mkdir()
        (lab / ".env").write_text("COMPOSE_PROJECT_NAME=es_old\nPORT_OFFSET=0\n")
        with self.assertRaisesRegex(ValueError, "conflicts with a saved Cribl"):
            self.elastic.remember(lab, lab)
        (lab / ".env").write_text(f"COMPOSE_PROJECT_NAME={project}\nPORT_OFFSET=500\n")
        for operation in (self.elastic.check_activation, self.elastic.check_cleanup):
            with self.assertRaisesRegex(ValueError, "project is already reserved by Cribl"):
                operation(lab)
        self.assertEqual(self.elastic.list(), [])

    def test_modified_elastic_project_cannot_redirect_cleanup(self):
        lab = self.home / "search"
        self.elastic.reserve(lab, "9.4.0")
        lab.mkdir()
        (lab / "PRODUCT").write_text("elastic\n")
        (lab / ".env").write_text("COMPOSE_PROJECT_NAME=different\nPORT_OFFSET=0\n")
        with self.assertRaisesRegex(ValueError, "differs from its catalog reservation"):
            self.elastic.check_cleanup(lab)

    def test_copied_deployment_files_cannot_target_another_saved_project(self):
        for name, db, version in (("cribl", self.cribl, "4.19.2"), ("elastic", self.elastic, "9.4.0")):
            with self.subTest(product=name):
                original = self.home / name
                project, offset = db.reserve(original, version)
                copied = self.home / (name + "-copy")
                copied.mkdir()
                (copied / "PRODUCT").write_text(name)
                (copied / ".env").write_text(f"COMPOSE_PROJECT_NAME={project}\nPORT_OFFSET={offset}\n")
                with self.assertRaisesRegex(ValueError, "conflict"):
                    db.check_cleanup(copied)
                self.assertEqual(db.get(original)["project"], project)

    def test_unused_reservations_release_without_deleting_docker_resources_or_files(self):
        docker = self.home / "docker"
        docker.write_text('#!/bin/sh\ntouch "$HOME/docker-called"\nexit 1\n')
        docker.chmod(0o700)
        for name, db, version in (("cribl", self.cribl, "4.19.2"), ("elastic", self.elastic, "9.4.0")):
            with self.subTest(product=name):
                target = self.home / name
                db.reserve(target, version)
                target.mkdir()
                (target / "PRODUCT").write_text(name)
                (target / "keep").touch()
                env = dict(os.environ, WORKDIR=str(target), TERM="dumb", PATH=str(self.home) + os.pathsep + os.environ["PATH"])
                result = subprocess.run(["bash", str(ROOT / f"deployment_labs/{name}/script.sh"), "cleanup", version, "--images"],
                                        env=env, text=True, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("unused deployment reservation", result.stdout)
                self.assertIsNone(db.get(target))
                self.assertFalse((self.home / "docker-called").exists())
                self.assertTrue((target / "keep").is_file())
