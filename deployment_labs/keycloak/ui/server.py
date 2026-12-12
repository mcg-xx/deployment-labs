#!/usr/bin/env python3
"""Keycloak adapter for the shared Deployment Labs dashboard."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(ROOT.parent.parent))

from deployment_labs import dashboard
from deployment_labs.catalog import VERSIONS
from deployment_labs.dashboard import read_catalog, selected_workdir
from deployment_labs.keycloak.ui.deployments import Catalog, read_identity
from deployment_labs.keycloak.ui.events import timeline
from deployment_labs.keycloak.ui.scenarios import FEATURES, IDENTITY, SETUPS, SETUP_IDS, WORKFLOWS
from deployment_labs.keycloak.ui.topologies import APP_PORT, DEMO_IMAGE, KEYCLOAK_IMAGE, KEYCLOAK_PORT, realm_name
from deployment_labs.registry import ReleaseRegistry
from deployment_labs.web import main


WORKSPACE = ("workflows", "Workflows", "⇥")
PRODUCT_LOGOS = {"/icons/keycloak.svg", "/icons/demo.svg", "/icons/reports.svg"}
ARCHITECTURE_IMAGES = {f"/architectures/{setup['id']}.svg": UI / "architectures" / f"{setup['id']}.svg"
                       for setup in SETUPS}
PAGE = {
    "product": "Keycloak",
    "overview": "Deployment overview",
    "controls": "Deployment controls",
    "version_label": "Keycloak version",
    "badge": "Identity & access",
    "cluster": IDENTITY["label"],
    "components": IDENTITY["components"],
    "description": IDENTITY["description"],
    "scenario_hint": "Open Workflows after setup. All four exercises share one realm.",
    "component_hint": "Demo apps include two SSO clients, an OIDC portal, a SAML service provider and an OAuth 2.0 service client.",
    "about": "Local development mode with a persistent H2 database. Use the demo accounts only in this lab. Sign in as admin to manage the training realm.",
    "docs_url": "https://www.keycloak.org/server/containers",
    "username": "admin",
    "link_id": "keycloak-link",
    "link_title": "Open the Keycloak admin console in a new tab.",
    "open_label": "Open Keycloak ↗",
    "first_lab": "first Keycloak deployment.",
    "inventory": "Keycloak releases and locally built demo images used by the identity labs.",
    "pull_image": "a Keycloak image",
    "brand_html": '<img class="brand-symbol" src="icons/keycloak.svg" alt="">',
}


def selected_features(value, setup="identity"):
    if not isinstance(setup, str) or setup not in SETUP_IDS:
        raise ValueError("Choose a supported Keycloak deployment setup.")
    if not isinstance(value, list) or any(item not in ("stack", "apps") for item in value):
        raise ValueError("Choose only supported Keycloak components.")
    return ["stack", "apps"] if "apps" in value or setup != "minimal" else ["stack"]


def compatible(version, features, setup="identity"):
    return (isinstance(version, str) and bool(VERSIONS["keycloak"].fullmatch(version))
            and isinstance(setup, str) and setup in SETUP_IDS and all(item in ("stack", "apps") for item in features))


def deployment_ports(offset, setup, features):
    if offset is None:
        return []
    return [{"service": label, "hostPort": host + offset, "containerPort": target,
             "protocol": "tcp", "enabled": feature in features}
            for label, host, target, feature in [("Keycloak", KEYCLOAK_PORT, 8080, "stack"),
                                                ("Demo apps", APP_PORT, 8000, "apps")]]


def fetch_tags(repository):
    tags = set()
    for page in range(1, 21):
        url = ("https://quay.io/api/v1/repository/keycloak/keycloak/tag/"
               f"?onlyActiveTags=true&limit=100&page={page}&filter_tag_name=like:26.")
        payload = json.loads(read_catalog(url))
        if (not isinstance(payload, dict) or not isinstance(payload.get("tags"), list)
                or type(payload.get("has_additional")) is not bool or payload.get("page") != page):
            raise ValueError("Quay returned an invalid Keycloak tag page.")
        for item in payload["tags"]:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise ValueError("Quay returned an invalid Keycloak tag.")
            if VERSIONS["keycloak"].fullmatch(item["name"]):
                tags.add(item["name"])
        if not payload["has_additional"]:
            if not tags:
                raise ValueError("Quay returned no supported Keycloak releases.")
            return tags
    raise ValueError("Too many Keycloak tag pages.")


class Registry(ReleaseRegistry):
    source = "Quay · keycloak/keycloak"
    registry_name = "Keycloak image registry"
    primary_image = KEYCLOAK_IMAGE
    release_tracks = ("26.4.0",)
    default_setup = "identity"
    selected_features = staticmethod(selected_features)
    compatible = staticmethod(compatible)
    fetch_tags = staticmethod(fetch_tags)

    @staticmethod
    def image_repositories(version, features):
        return {KEYCLOAK_IMAGE}


class Dashboard(dashboard.Dashboard):
    root = ROOT
    catalog_class = Catalog
    registry_class = Registry
    default_setup = "identity"
    features = FEATURES
    setups = SETUPS
    one_shot_services = set()
    selected_features = staticmethod(selected_features)
    compatible = staticmethod(compatible)
    deployment_ports = staticmethod(deployment_ports)
    registry_url = "https://quay.io/repository/keycloak/keycloak?tab=tags"
    requirements = ["Docker running with Compose V2 installed", "Python 3 and Bash",
                    "Internet access to Quay, Docker Hub and PyPI for the demo image"]
    repositories = {KEYCLOAK_IMAGE, DEMO_IMAGE, "docker.io/" + DEMO_IMAGE}
    component_conflict = "Choose a supported Keycloak setup."
    account = "Keycloak admin"

    def config(self):
        return {**super().config(), "workflows": WORKFLOWS}

    def deployment_commands(self, version, setup, pending):
        # All guided presets install the demo and API with the realm in one command.
        if setup != "minimal" and "stack" in pending:
            pending = ["stack"]
        if pending == ["apps"]:
            # Reject an extension before a job can mark an intact, stopped realm incomplete.
            docker, containers = self.containers()
            if not docker["available"]:
                raise ValueError(docker["error"])
            if not any(item["service"] == "keycloak" and item["state"] == "running"
                       and item["health"] == "healthy" for item in containers):
                raise ValueError("Start Keycloak and wait for it to become healthy before adding Demo apps.")
        return super().deployment_commands(version, setup, pending)

    def credential_sources(self):
        return [(".env", r"KC_BOOTSTRAP_ADMIN_PASSWORD=(.+)")]

    def product_actions(self):
        return {"api/demo-password": (200, self.demo_password), "api/events": (200, self.events)}

    def demo_password(self, data):
        account = data.get("account")
        if account not in ("alice", "bob"):
            raise ValueError("Choose alice or bob.")
        return self.read_password(data, account, [(".env", f"LAB_{account.upper()}_PASSWORD=(.+)")])

    def events(self, data):
        with self.operation_lock:
            if data.get("workdir") != str(self.workdir) or selected_workdir(str(self.workdir)) != self.workdir:
                raise ValueError("The selected deployment changed. Refresh and try again.")
            identity = read_identity(self.workdir)
            if not identity or identity[0] != self.project():
                raise ValueError("Select an initialized Keycloak deployment to read events.")
            docker, containers = self.containers()
            if not docker["available"]:
                raise ValueError(docker["error"])
            realm = realm_name(identity[1])
            workdir = str(self.workdir)
        # Read the captured container IDs outside the lock. The client discards stale results.
        return {"workdir": workdir, "realm": realm, "events": timeline(containers, realm)}

    def add_service_links(self, entry, containers):
        if not entry["ports"]:
            return
        entry["realm"] = realm_name(entry["ports"][0]["hostPort"] - KEYCLOAK_PORT)
        ports = {port["containerPort"]: port["hostPort"] for port in entry["ports"] if port["enabled"]}
        for container in containers:
            target = {"keycloak": 8080, "demo": 8000}.get(container["service"])
            if target not in ports or container["state"] != "running":
                continue
            host = ports[target]
            mapping = f"127.0.0.1:{host}->{target}/tcp"
            if mapping in container["ports"].split(", "):
                path = "/admin/" if target == 8080 else "/"
                container["serviceUrl"] = f"http://127.0.0.1:{host}{path}"


if __name__ == "__main__":
    main(legacy_product="keycloak")
