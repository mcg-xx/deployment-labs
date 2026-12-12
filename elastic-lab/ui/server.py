#!/usr/bin/env python3
"""Elastic deployment dashboard for the local Deployment Labs server."""

from html.parser import HTMLParser
from importlib import import_module
from pathlib import Path
import sys
import threading
import time
import urllib.parse

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
PRODUCT_LOGOS = {f"/icons/{name}.svg" for name in (
    "elasticsearch", "kibana", "elastic-agent", "metricbeat", "filebeat",
    "enterprise-search", "apm-server", "logstash", "beats", "minio", "docker",
)} | {"/icons/openldap.gif"}
if __package__:
    from .deployments import Catalog
    from .scenarios import SCENARIOS, preset_for
else:
    # Keep both product modules distinct even when loaded directly by file.
    sys.path.insert(0, str(ROOT.parent))
    Catalog = import_module("elastic-lab.ui.deployments").Catalog
    scenarios = import_module("elastic-lab.ui.scenarios")
    SCENARIOS, preset_for = scenarios.SCENARIOS, scenarios.preset_for

from deployment_labs import dashboard
from deployment_labs.catalog import VERSIONS
from deployment_labs.dashboard import now, read_catalog, safe_log, version_key
from deployment_labs.web import main


FEATURES = [
    {"id": "stack", "label": "Elastic Stack", "description": "Elasticsearch and Kibana in the selected deployment setup. Required for every deployment."},
    {"id": "fleet", "label": "Fleet Server", "description": "Elastic Agent management and modern APM integrations. Requires 7.13 or newer."},
    {"id": "monitor", "label": "Stack monitoring", "description": "Metricbeat and Filebeat monitoring. Requires 6.5 or newer."},
    {"id": "snapshot", "label": "Snapshots", "description": "A local MinIO snapshot repository using the Chainguard MinIO image."},
    {"id": "entsearch", "label": "Enterprise Search", "description": "Enterprise Search for versions 7.7 through 8.x."},
    {"id": "apm", "label": "Standalone APM", "description": "Legacy APM Server before 7.16. For newer versions select Fleet."},
    {"id": "ldap", "label": "LDAP", "description": "Example OpenLDAP realm and test users. Requires 7.x or newer."},
    {"id": "datagen", "label": "Sample data", "description": "Create a lab-events index with 24 synthetic web requests for Kibana and search exercises."},
]
FEATURE_IDS = [feature["id"] for feature in FEATURES]
SETUPS = [
    {"id": "minimal", "label": "Minimal lab", "components": "1 Elasticsearch node + Kibana", "description": "Learning, demos, lower resource use", "minMajor": 8, "features": []},
    {"id": "cluster", "label": "Cluster lab", "components": "3 Elasticsearch nodes + Kibana", "description": "Shards, replicas, node failures and recovery", "minMajor": 6, "features": []},
    {"id": "lifecycle", "label": "Data lifecycle lab", "components": "Hot/content node + warm node + Kibana", "description": "Practicing how older data moves between storage tiers", "minMajor": 8, "features": []},
    {"id": "ingestion", "label": "Ingestion lab", "components": "Elasticsearch + Kibana + Fleet/Elastic Agent", "description": "Collecting and processing logs, metrics and traces", "minMajor": 8, "features": ["fleet"]},
    {"id": "multi-cluster", "label": "Multi-cluster lab", "components": "Two separate Elasticsearch clusters + Kibana", "description": "Cross-cluster search and replication experiments", "minMajor": 8, "features": []},
    {"id": "dedicated", "label": "Dedicated-role lab", "components": "3 master nodes + separate data and ingest nodes + Kibana", "description": "Learning larger deployment architectures", "minMajor": 8, "features": []},
]
BASE_SETUPS = {setup["id"]: setup for setup in SETUPS}
SETUPS += [{**BASE_SETUPS[scenario["preset"]], "id": identifier, "preset": scenario["preset"],
            "label": scenario["title"], "description": scenario["description"],
            "minMajor": 8, "features": ["datagen"], "scenario": scenario}
           for identifier, scenario in SCENARIOS.items()]
ARCHITECTURE_DIAGRAMS = {f"/architectures/{setup['id']}.svg" for setup in SETUPS}
ARCHITECTURE_IMAGES = {path: UI / path[1:] for path in ARCHITECTURE_DIAGRAMS}
PRODUCT_LOGOS.add("/logo.png")
VERSION_RE = VERSIONS["elastic"]
ONE_SHOT_SERVICES = {"setup", "create_certs", "wait_until_ready", "mc"}


def deployment_status(containers):
    return dashboard.deployment_status(containers, ONE_SHOT_SERVICES)


def deployment_ports(offset, setup, features):
    if offset is None:
        return []
    setup = preset_for(setup)
    return [{"service": label, "hostPort": host + offset, "containerPort": target, "protocol": "tcp", "enabled": enabled}
            for label, host, target, enabled in [
                ("Elasticsearch", 9200, 9200, "stack" in features),
                ("Kibana", 5601, 5601, "stack" in features),
                ("Secondary Elasticsearch", 9201, 9200, setup == "multi-cluster"),
                ("Secondary transport", 9301, 9300, setup == "multi-cluster"),
                ("Fleet Server", 8220, 8220, "fleet" in features),
                ("APM intake", 8200, 8200, "fleet" in features or "apm" in features),
                ("MinIO", 9000, 9000, "snapshot" in features),
                ("Enterprise Search", 3002, 3002, "entsearch" in features),
                ("LDAP", 389, 389, "ldap" in features),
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
    return [feature for feature in FEATURE_IDS if feature == "stack" or feature in value or feature in required]


def compatible(version, features, setup="cluster"):
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        return False
    number = version_key(version)
    return not (
        number[0] < selected_setup(setup)["minMajor"]
        or any(feature not in FEATURE_IDS for feature in features)
        or ("apm" in features and "fleet" in features)
        or ("monitor" in features and number < (6, 5, 0))
        or ("fleet" in features and number < (7, 13, 0))
        or ("ldap" in features and number < (7, 0, 0))
        or ("entsearch" in features and not (7, 7, 0) <= number < (9, 0, 0))
        or ("apm" in features and number >= (7, 16, 0))
    )


def image_repositories(version, features):
    repositories = {"elasticsearch/elasticsearch", "kibana/kibana"}
    if "monitor" in features:
        repositories.update(("beats/metricbeat", "beats/filebeat"))
    if "fleet" in features:
        if version_key(version) >= (9, 0, 0):
            repositories.add("elastic-agent/elastic-agent-complete")
        elif version_key(version) >= (8, 1, 0):
            repositories.add("beats/elastic-agent-complete")
        else:
            repositories.add("beats/elastic-agent")
    if "entsearch" in features:
        repositories.add("enterprise-search/enterprise-search")
    if "apm" in features:
        repositories.add("apm/apm-server")
    return repositories


class CatalogLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def fetch_tags(repository):
    # The public registry catalog avoids slow authenticated Docker tag-list requests.
    path = f"/r/{repository}"
    tags, offset = set(), 0
    for _ in range(200):
        url = f"https://www.docker.elastic.co{path}?limit=1000&offset={offset}&show_snapshots=false"
        parser = CatalogLinks()
        parser.feed(read_catalog(url))
        next_offsets, found_images = [], False
        for href in parser.links:
            parsed = urllib.parse.urlsplit(urllib.parse.urljoin(url, href))
            if parsed.scheme != "https" or parsed.netloc != "www.docker.elastic.co":
                continue
            if parsed.path.startswith(path + ":"):
                found_images = True
                tag = parsed.path[len(path) + 1:]
                if VERSION_RE.fullmatch(tag):
                    tags.add(tag)
            elif parsed.path == path:
                query = urllib.parse.parse_qs(parsed.query)
                value = query.get("offset", ["0"])[0]
                if value.isdigit() and offset < int(value) <= 200000:
                    next_offsets.append(int(value))
        if not found_images:
            raise ValueError("The Elastic image catalog returned no image tags.")
        if not next_offsets:
            return tags
        offset = min(next_offsets)
    raise ValueError("Unexpected registry pagination.")


class Registry:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def versions(self, features, refresh=False, setup="cluster"):
        features = selected_features(features, setup)
        with self.lock:
            required = set().union(*(image_repositories(version, features) for version in ("7.15.0", "8.1.0", "9.0.0")))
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
                candidates = self.cache["elasticsearch/elasticsearch"][0]
                versions = sorted((version for version in candidates if compatible(version, features, setup)
                                   and all(version in self.cache[repo][0] for repo in image_repositories(version, features))), key=version_key, reverse=True)
            result = {"versions": versions, "source": "docker.elastic.co", "updatedAt": min((self.cache[repo][2] for repo in required if repo in self.cache), default=None), "stale": bool(errors)}
            if errors:
                result["error"] = "Could not refresh the Elastic registry. " + ("Showing cached versions. " if not missing else "No complete version catalog is available. ") + "; ".join(errors)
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
    registry_url = "https://www.docker.elastic.co/"
    requirements = ["Docker running with Compose installed", "jq, curl and openssl",
                    "Linux / WSL 2 vm.max_map_count >= 1048576 (or macOS)"]
    repositories = {"docker.elastic.co/" + repository
                    for version in ("7.15.0", "8.1.0", "9.0.0")
                    for repository in image_repositories(version, FEATURE_IDS)} | {
                        "cgr.dev/chainguard/minio", "cgr.dev/chainguard/minio-client",
                        "minio/minio", "minio/mc", "osixia/openldap",
                    }
    component_conflict = "The selected components conflict with this deployment. Fleet and standalone APM both require port 8200."
    account = "elastic"

    def credential_sources(self):
        version = (self.workdir / "VERSION").read_text().strip()
        sources = [(".env", r"ELASTIC_PASSWORD=(.+)")]
        # Older 6/7 labs kept the final password in notes after replacing the bootstrap password.
        if version.startswith(("6.", "7.")):
            sources.insert(0, ("notes", r"PASSWORD elastic = (.+)"))
        return sources


if __name__ == "__main__":
    main(legacy_product="elastic")
