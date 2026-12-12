#!/usr/bin/env python3
"""Deploy a local Keycloak training realm, with optional protocol demos."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request

if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from deployment_labs import compose
from deployment_labs.compose import run, write_compose
from deployment_labs.files import private_write
from deployment_labs.keycloak.ui.deployments import Catalog, read_identity
from deployment_labs.keycloak.ui.scenarios import SETUP_IDS
from deployment_labs.keycloak.ui.topologies import (
    CREDENTIALS, KEYCLOAK_PORT, build_apps, build_stack, demo_url, issuer, realm_config, realm_name, validate_version,
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def wait_ready(offset, apps, timeout=300):
    """Check the imported issuer and demo verification keys, not just open sockets."""
    expected = issuer(offset)
    url = demo_url(offset) + "/health" if apps else expected + "/.well-known/openid-configuration"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with HTTP.open(url, timeout=4) as response:
                payload = json.loads(response.read(256 * 1024))
            if isinstance(payload, dict) and payload.get("issuer") == expected:
                return
        except urllib.error.HTTPError as error:
            error.close()
        except (OSError, ValueError):
            pass
        time.sleep(2)
    target = "demo apps" if apps else "training realm"
    raise RuntimeError(f"Timed out waiting for the {target}. Inspect the containers and their logs.")


class Deployment:
    def __init__(self, workdir, catalog=None):
        self.workdir = workdir
        self.catalog = catalog or Catalog()

    def compose(self, *arguments, apps=False, capture=False):
        files = ["-f", "stack-compose.yml"]
        if apps:
            files.extend(["-f", "apps-compose.yml"])
        # Compose gives shell variables precedence over --env-file. A different
        # lab's exported credentials must never override the generated values.
        env = {key: value for key, value in os.environ.items() if key not in CREDENTIALS}
        run([*self.command, "-p", self.project, "--project-directory", str(self.workdir),
             "--env-file", ".env", *files, *arguments], cwd=self.workdir, timeout=900, capture=capture, env=env)

    def start(self, apps):
        if apps:
            # The build context contains only the bundled demo, never lab credentials.
            source = Path(__file__).resolve().parents[1] / "demo"
            shutil.copytree(source, self.workdir / "demo", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copyfile(source.parent / "ui/icons/keycloak.svg", self.workdir / "demo/static/keycloak.svg")
            write_compose(self.workdir / "apps-compose.yml", build_apps(self.offset))
        self.compose("config", "--quiet", apps=apps, capture=True)
        if apps:
            print("Building the demo apps and reports API…", flush=True)
            self.compose("build", "demo", apps=True)
            self.compose("up", "-d", "--no-deps", "reports", "demo", apps=True)
        else:
            self.compose("pull", "keycloak")
            # Copy once into the named volume, including on Docker Desktop hosts
            # where the selected directory is outside the shared filesystem.
            self.compose("create", "keycloak")
            self.compose("cp", "./import", "keycloak:/opt/keycloak/data/")
            self.compose("start", "keycloak")
        compose.record_images(self.workdir, self.project, run)
        print("Checking the demo apps…" if apps else "Checking the imported Keycloak realm…", flush=True)
        wait_ready(self.offset, apps)

    def create(self, version, setup):
        validate_version(version)
        if setup not in SETUP_IDS:
            raise ValueError("Choose a supported Keycloak deployment setup.")
        if self.workdir.exists():
            raise ValueError("That deployment directory already exists. Choose a new directory.")
        run(["docker", "info"])
        self.command = compose.compose_command()
        self.project, self.offset = compose.prepare_directory(self.catalog, self.workdir, version, run)
        marker = self.workdir / ".dashboard-incomplete"
        private_write(marker, "Keycloak setup is unfinished. Inspect the deployment and its activity log.\n")
        env = f"COMPOSE_PROJECT_NAME={self.project}\nPORT_OFFSET={self.offset}\n"
        private_write(self.workdir / ".env", env + "".join(f"{key}={secrets.token_urlsafe(32)}\n" for key in CREDENTIALS))
        private_write(self.workdir / "VERSION", version + "\n")
        private_write(self.workdir / "SETUP", setup + "\n")
        # Keycloak runs as a non-root UID. The import contains placeholders only.
        imports = self.workdir / "import"
        imports.mkdir()
        imports.chmod(0o755)
        realm = imports / (realm_name(self.offset) + "-realm.json")
        private_write(realm, json.dumps(realm_config(self.offset), indent=2) + "\n")
        realm.chmod(0o644)
        write_compose(self.workdir / "stack-compose.yml", build_stack(version, self.offset))
        print(f"Deploying Keycloak {version} in {self.workdir}", flush=True)
        self.start(apps=False)
        if setup != "minimal":
            self.start(apps=True)
        marker.unlink()
        print(f"Open http://127.0.0.1:{KEYCLOAK_PORT + self.offset}/admin/ and sign in as admin. "
              f"Select realm {realm_name(self.offset)}. Open Workflows in the dashboard for the exercises.", flush=True)

    def add_apps(self, version):
        validate_version(version)
        identity = read_identity(self.workdir)
        if not identity or (self.workdir / "VERSION").read_text().strip() != version:
            raise ValueError("Select an existing Keycloak lab with the requested version.")
        if (self.workdir / "SETUP").read_text().strip() not in SETUP_IDS or not (self.workdir / "stack-compose.yml").is_file():
            raise ValueError("The saved Keycloak setup is incomplete.")
        self.catalog.check_activation(self.workdir)
        self.project, self.offset = identity
        marker = self.workdir / ".dashboard-incomplete"
        if (self.workdir / "apps-compose.yml").is_file():
            if marker.exists():
                raise ValueError("Demo app setup is incomplete. Inspect the deployment and its activity log.")
            print("The demo apps are already included in this lab.", flush=True)
            return
        self.command = compose.compose_command()
        wait_ready(self.offset, apps=False, timeout=30)
        private_write(marker, "Demo app setup is unfinished. Inspect the deployment and its activity log.\n")
        self.start(apps=True)
        marker.unlink()
        print("Demo apps are ready. Open Workflows in the dashboard.", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    stack = actions.add_parser("stack", help="Create a new Keycloak deployment")
    stack.add_argument("version", type=validate_version)
    stack.add_argument("setup", choices=sorted(SETUP_IDS), default="identity", nargs="?")
    apps = actions.add_parser("apps", help="Add demo apps to a minimal lab")
    apps.add_argument("version", type=validate_version)
    cleanup = actions.add_parser("cleanup", help="Remove this deployment and its stored data")
    cleanup.add_argument("version", type=validate_version, nargs="?")
    cleanup.add_argument("--images", action="store_true", help="Remove unused deployment images")
    args = parser.parse_args(argv)
    try:
        deployment = Deployment(compose.deployment_path("keycloak", args.version))
        if args.action == "stack":
            deployment.create(args.version, args.setup)
        elif args.action == "apps":
            deployment.add_apps(args.version)
        else:
            compose.cleanup(deployment.catalog, deployment.workdir, args.version, args.images, run)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        print(f"Keycloak lab action failed: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
