"""The opt-in Docker runner must only operate on its own temporary lab."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from . import live_scenarios as live


class LiveScenarioRunnerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / "temporary labs"
        self.base.mkdir()
        self.report = self.root / "checks.json"

    def run_checks(self, cleanup_error=False):
        def launch(workdir, action, version, *args):
            self.assertEqual(workdir.parent, self.base)
            if action == "stack":
                workdir.mkdir()
            if action == "cleanup":
                if cleanup_error:
                    raise RuntimeError("Docker unavailable")
                workdir.rmdir()

        argv = ["live_scenarios.py", "--report", str(self.report), "log-search", "filtered-alias"]
        with patch.object(live.tempfile, "mkdtemp", return_value=str(self.base)), \
             patch.object(live.sys, "argv", argv), patch.object(live, "launch", side_effect=launch) as commands, \
             patch.object(live, "verify", return_value={"documents": 24}), patch("builtins.print"), \
             patch.object(live.Catalog, "get", return_value=None):
            code = live.main()
        return code, commands, json.loads(self.report.read_text())

    def test_successful_checks_use_separate_labs_and_remove_only_their_own_files(self):
        code, commands, results = self.run_checks()
        self.assertEqual(code, 0)
        self.assertFalse(self.base.exists())
        self.assertEqual([result["status"] for result in results], ["passed", "passed"])
        self.assertEqual(commands.call_args_list, [operation for name in ("log-search", "filtered-alias")
                         for operation in (call(self.base / name, "stack", "9.4.0", name),
                                           call(self.base / name, "datagen", "9.4.0"),
                                           call(self.base / name, "cleanup", "9.4.0"))])

    def test_cleanup_failure_retains_the_directory_and_stops_before_the_next_exercise(self):
        code, _, results = self.run_checks(cleanup_error=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "failed")
        self.assertEqual(results[0]["cleanupError"], "Docker unavailable")
        self.assertEqual(results[0]["retainedDirectory"], str(self.base / "log-search"))
        self.assertTrue((self.base / "log-search").is_dir())

    def test_replica_exercise_rejects_ambiguous_containers(self):
        with patch.object(live.subprocess, "check_output", return_value="aaaaaaaaaaaa\nbbbbbbbbbbbb\n") as listing, \
             patch.object(live.subprocess, "run") as docker:
            with self.assertRaisesRegex(RuntimeError, "unique es02"):
                live.replica_recovery(None, self.base, "es_scenario")
        self.assertIn("label=com.docker.compose.project.working_dir=" + str(self.base), listing.call_args.args[0])
        self.assertIn("label=com.docker.compose.project=es_scenario", listing.call_args.args[0])
        self.assertIn("label=com.docker.compose.service=es02", listing.call_args.args[0])
        docker.assert_not_called()
