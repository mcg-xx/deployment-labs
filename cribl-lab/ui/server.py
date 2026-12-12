#!/usr/bin/env python3
"""Cribl deployment dashboard for the local Deployment Labs server."""

from importlib import import_module
import json
from pathlib import Path
import re
import sys
import threading
import time
import urllib.parse

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
PRODUCT_LOGOS = {"/icons/cribl.svg", "/icons/cribl-stream.svg", "/icons/cribl-edge.svg", "/icons/docker.svg", "/icons/cribl-deployment-lab.png"}
if __package__:
    from .deployments import Catalog
    from .scenarios import SCENARIOS
else:
    # Keep both product modules distinct even when loaded directly by file.
    sys.path.insert(0, str(ROOT.parent))
    Catalog = import_module("cribl-lab.ui.deployments").Catalog
    SCENARIOS = import_module("cribl-lab.ui.scenarios").SCENARIOS

from deployment_labs import dashboard
from deployment_labs.catalog import VERSIONS
from deployment_labs.dashboard import now, read_catalog, safe_log, version_key
from deployment_labs.web import main


FEATURES = [
    {"id": "stack", "label": "Cribl core", "description": "Cribl Stream or Edge in the selected deployment setup. Required for every deployment."},
    {"id": "edge", "label": "Cribl Edge", "description": "Collect data at the edge; managed by the Leader in distributed labs.", "setups": ["cluster", "scaled", "edge", "hybrid"]},
    {"id": "datagen", "label": "Sample data", "description": "Native Cribl Datagen sends sample events to a DevNull destination for pipeline practice."},
]
FEATURE_IDS = [feature["id"] for feature in FEATURES]
SETUPS = [
    {"id": "minimal", "label": "Minimal lab", "components": "1 standalone Cribl Stream instance", "description": "Learning pipelines with lower resource use", "minMajor": 4, "features": []},
    {"id": "cluster", "label": "Distributed Stream lab", "components": "1 Leader + 2 Stream Workers", "description": "Worker Groups, routing and distributed processing", "minMajor": 4, "features": []},
    {"id": "scaled", "label": "Scaled Stream lab", "components": "1 Leader + 4 Stream Workers", "description": "Larger Worker Groups and processing capacity", "minMajor": 4, "features": []},
    {"id": "edge", "label": "Standalone Edge lab", "components": "1 standalone Cribl Edge instance", "description": "Explore collection and processing at the edge", "minMajor": 4, "features": ["edge"]},
    {"id": "hybrid", "label": "Stream + Edge lab", "components": "1 Leader + 2 Stream Workers + 2 managed Edge Nodes", "description": "Manage Stream Worker Groups and Edge Fleets together", "minMajor": 4, "features": ["edge"]},
    {"id": "multi-instance", "label": "Multi-instance lab", "components": "2 independent Cribl Stream instances", "description": "Compare pipelines and configurations in separate instances", "minMajor": 4, "features": []},
]
BASE_SETUPS = {setup["id"]: setup for setup in SETUPS}
SETUPS += [{**BASE_SETUPS[scenario["preset"]], "id": identifier, "preset": scenario["preset"],
            "label": scenario["title"], "description": scenario["description"],
            "features": scenario.get("features", BASE_SETUPS[scenario["preset"]]["features"]),
            "scenario": scenario}
           for identifier, scenario in SCENARIOS.items()]
ARCHITECTURE_IMAGES = {f"/architectures/{setup['id']}.png": ROOT / "docs/assets/imagegen/architectures" / f"{setup['id']}.png"
                       for setup in SETUPS}
ARCHITECTURE_IMAGES.update({f"/architectures/{setup['id']}.svg": UI / "architectures" / f"{setup['id']}.svg"
                            for setup in SETUPS})
VERSION_RE = VERSIONS["cribl"]
ONE_SHOT_SERVICES = {"setup"}


def deployment_status(containers):
    return dashboard.deployment_status(containers, ONE_SHOT_SERVICES)


def deployment_ports(offset, setup, features):
    if offset is None:
        return []
    setup = SCENARIOS.get(setup, {}).get("preset", setup)
    distributed = setup in {"cluster", "scaled", "hybrid"}
    return [{"service": label, "hostPort": host + offset, "containerPort": target, "protocol": "tcp", "enabled": enabled}
            for label, host, target, enabled in [
                ("Cribl Leader" if distributed else "Cribl Stream", 9000, 9000, "stack" in features and setup != "edge"),
                ("Secondary Cribl Stream", 9001, 9000, setup == "multi-instance"),
                ("Worker 1 UI", 9010, 9000, distributed),
                ("Worker 2 UI", 9011, 9000, distributed),
                ("Worker 3 UI", 9012, 9000, setup == "scaled"),
                ("Worker 4 UI", 9013, 9000, setup == "scaled"),
                ("Edge 1 UI", 9420, 9420, "edge" in features),
                ("Edge 2 UI", 9421, 9420, "edge" in features and setup != "edge"),
                ("Syslog TCP (configure Source)", 9514, 9514, "stack" in features),
                ("HTTP Event Collector (configure Source)", 8088, 8088, "stack" in features),
            ]]


def selected_setup(value):
    if isinstance(value, str):
        for setup in SETUPS:
            if setup["id"] == value:
                return setup
    raise ValueError("Choose a supported deployment setup.")


def selected_features(value, setup="cluster"):
    if not isinstance(value, list) or any(not isinstance(item, str) or item not in FEATURE_IDS for item in value):
        raise ValueError("Choose only supported deployment components.")
    required = selected_setup(setup)["features"]
    selected = [feature for feature in FEATURE_IDS if feature == "stack" or feature in value or feature in required]
    setup = SCENARIOS.get(setup, {}).get("preset", setup)
    if "edge" in selected and setup not in {"cluster", "scaled", "edge", "hybrid"}:
        raise ValueError("Managed Edge Nodes require a distributed Stream setup.")
    return selected


def compatible(version, features, setup="cluster"):
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        return False
    selected = selected_setup(setup)
    setup = SCENARIOS.get(setup, {}).get("preset", setup)
    return (version_key(version)[0] >= selected["minMajor"]
            and all(feature in FEATURE_IDS for feature in features)
            and ("edge" not in features or setup in {"cluster", "scaled", "edge", "hybrid"}))


def image_repositories(version, features):
    return {"cribl/cribl"}


def fetch_tags(repository):
    path = f"/v2/repositories/{repository}/tags"
    url = f"https://hub.docker.com{path}?page_size=100"
    tags, seen = set(), set()
    for _ in range(200):
        if url in seen:
            raise ValueError("Unexpected registry pagination.")
        seen.add(url)
        payload = json.loads(read_catalog(url))
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("The Cribl image catalog returned invalid image tags.")
        for image in payload["results"]:
            if not isinstance(image, dict) or not isinstance(image.get("name"), str):
                raise ValueError("The Cribl image catalog returned invalid image tags.")
            if VERSION_RE.fullmatch(image["name"]):
                tags.add(image["name"])
        next_url = payload.get("next")
        if next_url is None:
            if not tags:
                raise ValueError("The Cribl image catalog returned no stable image tags.")
            return tags
        if not isinstance(next_url, str):
            raise ValueError("Unexpected registry pagination.")
        parsed = urllib.parse.urlsplit(next_url)
        if parsed.scheme != "https" or parsed.netloc != "hub.docker.com" or parsed.path.rstrip("/") != path:
            raise ValueError("Unexpected registry pagination destination.")
        url = next_url
    raise ValueError("Unexpected registry pagination.")


class Registry:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def versions(self, features, refresh=False, setup="cluster"):
        features = selected_features(features, setup)
        with self.lock:
            required = image_repositories("4.0.0", features)
            pending = [repo for repo in required if refresh or repo not in self.cache or time.monotonic() - self.cache[repo][1] > 900]
            errors = []
            if pending:
                limit = threading.Semaphore(4)

                def fetch(repo):
                    with limit:
                        try:
                            self.cache[repo] = (fetch_tags(repo), time.monotonic(), now())
                        except (OSError, ValueError, KeyError) as error:
                            errors.append(f"{repo}: {safe_log(str(error))}")

                # Registry requests must not keep Python alive after the HTTP server exits.
                workers = [threading.Thread(target=fetch, args=(repo,), daemon=True) for repo in pending]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()
            missing = required.difference(self.cache)
            versions = []
            if not missing:
                candidates = self.cache["cribl/cribl"][0]
                versions = sorted((version for version in candidates if compatible(version, features, setup)
                                   and all(version in self.cache[repo][0] for repo in image_repositories(version, features))), key=version_key, reverse=True)
            result = {"versions": versions, "source": "Docker Hub · cribl/cribl", "updatedAt": min((self.cache[repo][2] for repo in required if repo in self.cache), default=None), "stale": bool(errors)}
            if errors:
                result["error"] = "Could not refresh the Cribl image registry. " + ("Showing cached versions. " if not missing else "No complete version catalog is available. ") + "; ".join(errors)
            return result


class Dashboard(dashboard.Dashboard):
    root = ROOT
    catalog_class = Catalog
    registry_class = Registry
    features = FEATURES
    setups = SETUPS
    one_shot_services = ONE_SHOT_SERVICES
    selected_features = staticmethod(selected_features)
    compatible = staticmethod(compatible)
    deployment_ports = staticmethod(deployment_ports)
    registry_url = "https://hub.docker.com/r/cribl/cribl/tags"
    requirements = ["Docker running with Compose V2 installed", "Python 3 and Bash",
                    "Internet access to Docker Hub and enough memory for the selected topology"]
    repositories = {"cribl/cribl", "docker.io/cribl/cribl"}
    component_conflict = "The selected components conflict with this deployment setup."
    account = "Cribl admin"

    def credential_sources(self):
        return [(".env", r"CRIBL_ADMIN_PASSWORD=(.+)")]

    def status(self):
        result = super().status()
        result["criblUrl"] = result["deployment"].get("criblUrl")
        return result

    def add_service_links(self, entry, containers):
        entry["criblUrl"] = None
        for container in containers:
            port = 9420 if entry["setup"] == "edge" and container["service"] == "edge1" else 9000
            accessible = container["service"] in {"leader", "stream", "stream2"} or (entry["setup"] == "edge" and container["service"] == "edge1")
            match = re.search(rf"(?:^|, )127\.0\.0\.1:([0-9]+)->{port}/tcp(?:,|$)", container["ports"])
            container["criblUrl"] = (f"http://127.0.0.1:{match[1]}" if accessible and match and container["state"] == "running" and 0 < int(match[1]) <= 65535 else None)
            if container["criblUrl"] and (entry["criblUrl"] is None or container["service"] in {"leader", "stream"}):
                entry["criblUrl"] = container["criblUrl"]


if __name__ == "__main__":
    main(legacy_product="cribl")
