import copy
import importlib.util
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("topologies", ROOT / "ui/topologies.py")
topologies = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(topologies)


def fixture():
    node = {
        "image": "elasticsearch:8.19.0", "container_name": "es01",
        "ports": [{"target": 9200, "published": "9200"}],
        "environment": {
            "node.name": "es01", "node.roles": topologies.ALL_ROLES,
            "cluster.name": "lab", "cluster.initial_master_nodes": "es01,es02,es03",
            "discovery.seed_hosts": "es02,es03", "node.attr.data": "hot",
            "ELASTIC_PASSWORD": "test-password",
            "xpack.security.http.ssl.key": "certs/es01/es01.key",
        },
        "volumes": [{"type": "volume", "source": "data01", "target": "/usr/share/elasticsearch/data"}],
    }
    return {
        "services": {
            "setup": {"command": ["bash", "-c", 'echo -ne "instances:\\n" "  - name: kibana\\n" > config/certs/instances.yml;']},
            "es01": node, "es02": copy.deepcopy(node), "es03": copy.deepcopy(node),
            "kibana": {"environment": {"ELASTICSEARCH_HOSTS": "https://es01:9200"}},
        },
        "volumes": {name: {"name": f"es_{name}"} for name in ("data01", "data02", "data03")},
    }


class TopologyTests(unittest.TestCase):
    def test_all_presets_have_independent_storage_and_valid_references(self):
        source = fixture()
        original = copy.deepcopy(source)
        for setup, roles in topologies.PRESETS.items():
            with self.subTest(setup=setup):
                config = topologies.apply_topology(source, setup)
                services = config["services"]
                self.assertEqual({name for name in services if re.fullmatch(r"es\d+", name)}, set(roles))
                self.assertEqual(set(config["volumes"]), {f"data{name[2:]}" for name in roles})
                for name, expected in roles.items():
                    node = services[name]
                    self.assertEqual(node["environment"]["node.roles"], expected)
                    self.assertEqual(node["environment"]["xpack.security.http.ssl.key"], f"certs/{name}/{name}.key")
                    self.assertEqual(node["volumes"][0]["source"], f"data{name[2:]}")
                    self.assertTrue(set(node["depends_on"]).issubset(services))
                self.assertEqual(services["kibana"]["environment"]["ELASTICSEARCH_HOSTS"], "https://es01:9200")
                self.assertTrue(set(services["kibana"]["depends_on"]).issubset(services))
        self.assertEqual(source, original)
        self.assertEqual(topologies.apply_topology(source, "cluster"), source)

    def test_lifecycle_and_dedicated_master_roles(self):
        for setup, masters in (("lifecycle", {"es01", "es02"}), ("dedicated", {"es02", "es03", "es04"})):
            config = topologies.apply_topology(fixture(), setup)
            for name in topologies.PRESETS[setup]:
                environment = config["services"][name]["environment"]
                self.assertEqual(set(environment["discovery.seed_hosts"].split(",")), masters)
                self.assertEqual("cluster.initial_master_nodes" in environment, name in masters)
        warm = topologies.apply_topology(fixture(), "lifecycle")["services"]["es02"]["environment"]
        self.assertIn("data_warm", warm["node.roles"])
        self.assertNotIn("data_hot", warm["node.roles"])

    def test_presets_keep_versioned_names_and_stable_service_addresses(self):
        for suffix in ("", "_912", "_8190"):
            source = fixture()
            for name, service in source["services"].items():
                service["container_name"] = name + suffix
                if name.startswith("es"):
                    service["environment"]["node.name"] = name
            for setup in ("cluster", *topologies.PRESETS):
                with self.subTest(setup=setup, suffix=suffix):
                    config = topologies.apply_topology(source, setup)
                    for name, service in config["services"].items():
                        self.assertEqual(service["container_name"], name + suffix)
                        if name.startswith("es"):
                            self.assertEqual(service["environment"]["node.name"], name)
                    self.assertEqual(config["services"]["kibana"]["environment"]["ELASTICSEARCH_HOSTS"], "https://es01:9200")

    def test_isolated_single_node_clusters(self):
        config = topologies.apply_topology(fixture(), "multi-cluster")
        first, second = (config["services"][name] for name in ("es01", "es02"))
        self.assertNotEqual(first["environment"]["cluster.name"], second["environment"]["cluster.name"])
        self.assertEqual(first["environment"]["ELASTIC_PASSWORD"], second["environment"]["ELASTIC_PASSWORD"])
        self.assertEqual({port["published"] for port in second["ports"]}, {"9201", "9301"})
        for node in (first, second):
            self.assertEqual(node["environment"]["discovery.type"], "single-node")
            self.assertNotIn("cluster.initial_master_nodes", node["environment"])
            self.assertNotIn("discovery.seed_hosts", node["environment"])

    def test_new_projects_keep_compose_names_and_secondary_port_offset(self):
        source = fixture()
        for service in source["services"].values():
            service.pop("container_name", None)
        source["services"]["es01"]["ports"][0]["published"] = "19200"
        for setup in ("cluster", *topologies.PRESETS):
            config = topologies.apply_topology(source, setup)
            self.assertTrue(all("container_name" not in service for service in config["services"].values()))
            if setup == "multi-cluster":
                self.assertEqual({port["published"] for port in config["services"]["es02"]["ports"]}, {"19201", "19301"})

    def test_invalid_setup_or_configuration_is_rejected(self):
        for config, setup in ((fixture(), "unknown"), ({}, "minimal"), ({"services": {"es01": {}}}, "dedicated")):
            with self.assertRaises(ValueError):
                topologies.apply_topology(config, setup)

    def test_cli_is_atomic_and_keeps_secret_config_private(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source, destination = directory / "source.json", directory / "stack-compose.yml"
            source.write_text(json.dumps(fixture()))
            subprocess.run(["python3", str(ROOT / "ui/topologies.py"), "minimal", str(source), str(destination)], check=True)
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
            before = destination.read_bytes()
            source.write_text("invalid JSON")
            result = subprocess.run(["python3", str(ROOT / "ui/topologies.py"), "dedicated", str(source), str(destination)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(destination.read_bytes(), before)
            self.assertFalse(list(directory.glob(".stack-compose-*")))


@unittest.skipUnless(shutil.which("docker"), "Docker Compose is unavailable")
class ComposeTopologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
            raise unittest.SkipTest("Docker Compose is unavailable")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.directory = Path(cls.temporary.name)
        workdir = cls.directory / "generated"
        generate = r'''
tput() { :; }
source <(awk '$0 == "if [ \"${1}\" != \"cleanup\" ]; then" {exit} {print}' "$1/script.sh")
WORKDIR=$2
VERSION=8.19.0
checkmaxmapcount() { :; }
checkdocker() { :; }
checkcontainer() { :; }
prepare_deployment() { DEPLOYMENT_PROJECT=es_test; PORT_OFFSET=10000; }
mark_initialized() { :; }
pullimage() { :; }
chown() { :; }
openssl() { printf '%050d\n' 0; }
compose() { return 17; }
(stack "$VERSION")
[[ $? != 0 && -f "$WORKDIR/stack-compose.yml" ]]
'''
        subprocess.run(["bash", "-c", generate, "bash", str(ROOT), str(workdir)], check=True, capture_output=True)
        result = subprocess.run(["docker", "compose", "-f", str(workdir / "stack-compose.yml"), "config", "--format", "json"], check=True, capture_output=True, text=True)
        cls.config = json.loads(result.stdout)

    def test_real_compose_accepts_every_transformed_preset(self):
        for setup in topologies.PRESETS:
            with self.subTest(setup=setup):
                path = self.directory / f"{setup}.yml"
                path.write_text(json.dumps(topologies.apply_topology(self.config, setup)))
                result = subprocess.run(["docker", "compose", "-f", str(path), "config", "--format", "json"], check=True, capture_output=True, text=True)
                normalized = json.loads(result.stdout)
                self.assertEqual(normalized["services"]["es01"]["environment"]["node.name"], "es01")
                for name, service in normalized["services"].items():
                    self.assertNotIn("container_name", service)

    def test_real_setup_command_generates_all_dedicated_certificates(self):
        config = topologies.apply_topology(self.config, "dedicated")
        command = config["services"]["setup"]["command"][-1]
        subprocess.run(["bash", "-n", "-c", command], check=True, capture_output=True)
        fragment = re.search(r'echo -ne\s+(.*?)>\s*config/certs/instances.yml;', command, re.S)
        self.assertIsNotNone(fragment)
        result = subprocess.run(["bash", "-c", "echo -ne " + fragment[1]], check=True, capture_output=True, text=True)
        names = re.findall(r"^   - name: (.+)$", result.stdout, re.M)
        for name in ("es01", "es02", "es03", "es04", "es05", "kibana", "fleet"):
            self.assertEqual(names.count(name), 1)
        self.assertEqual(result.stdout.count("\n     dns:\n"), len(names))


if __name__ == "__main__":
    unittest.main()
