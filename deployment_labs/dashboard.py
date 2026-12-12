"""Common deployment state, Docker controls and job lifecycle for a product dashboard."""

import copy
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import urllib.request

from .catalog import BASE_PORTS, DEFAULT_DIR, PROJECT_PREFIX, VERSIONS, catalog_path, read_identity
from .diagnostics import docker_diagnostic
from .files import private_write


ROOT = Path(__file__).resolve().parents[1]
PRODUCT_DIRS = {ROOT / "deployment_labs" / name for name in BASE_PORTS}
ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
SECRET_RE = re.compile(r"password|passwd|token|secret|credential|encryption.?key|to login|user[12]/user[12]|authorization|api.?key", re.I)


def deployment_status(containers, one_shot_services):
    if all(container["state"] in {"exited", "dead"} for container in containers):
        return "STOPPED"
    running = starting = stopped = degraded = unknown = False
    for container in containers:
        state, health = container["state"], container["health"]
        one_shot = container["service"] in one_shot_services
        if state in {"dead", "restarting", "paused"} or health == "unhealthy":
            degraded = True
        elif state == "exited":
            if not container["status"].startswith("Exited (0)"):
                degraded = True
            elif not one_shot:
                stopped = True
        elif state == "created" or (state == "running" and (health == "starting" or one_shot)):
            starting = True
        elif state == "running" and health in {"", "healthy"}:
            running = True
        else:
            unknown = True
    if degraded or (stopped and (running or starting)):
        return "DEGRADED"
    if unknown:
        return "UNKNOWN"
    if starting:
        return "STARTING"
    return "UP" if running else "STOPPED"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def version_key(value):
    return tuple(int(part) for part in value.split("."))


def selected_workdir(value):
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 for char in value):
        raise ValueError("Enter an absolute deployment directory or a path beginning with ~/.")
    try:
        path = Path(value.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError("Enter an absolute deployment directory or a path beginning with ~/.")
        if path.is_symlink():
            raise ValueError("Choose a deployment directory, not a symbolic link.")
        path = path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError("The deployment directory could not be resolved.") from error
    if path in {Path.home().resolve(), ROOT, *PRODUCT_DIRS, ROOT / "deployment_labs", ROOT / "docs", ROOT / "tests", *Path.home().resolve().parents, *ROOT.parents}:
        raise ValueError("Choose a dedicated deployment directory, not your home, project or a parent directory.")
    if path.exists() and not path.is_dir():
        raise ValueError("The deployment directory must be a directory, not a file.")
    return path


def safe_log(line):
    line = ANSI_RE.sub("", line)
    line = "".join(character for character in line if character.isprintable() or character == "\t").strip()
    line = line.lstrip("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏ ")
    if SECRET_RE.search(line):
        return "[Credential-related output hidden; see .env in the deployment directory locally.]"
    return line[:1000]


def read_catalog(url):
    with urllib.request.urlopen(url, timeout=20) as response:
        data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("Registry response is too large.")
        return data.decode("utf-8", errors="replace")


class Dashboard:
    """One product's selection, credentials, background job and exit policy."""

    default_setup = "cluster"

    def product_actions(self):
        """Additional product endpoints share the dashboard's request and CSRF checks."""
        return {}

    def discover_legacy(self):
        """Recover one verified pre-catalog lab, including stopped containers."""
        product = self.catalog.product
        prefix = PROJECT_PREFIX[product]
        _, containers = self.containers(all_deployments=True)
        paths = set()
        for project, path in {(item["project"], item["workdir"]) for item in containers}:
            if project != prefix and not project.startswith(prefix + "_"):
                continue
            try:
                workdir = selected_workdir(path)
                if str(workdir) != path:
                    continue
                files = (workdir / "VERSION", workdir / "stack-compose.yml")
                if any(file.is_symlink() or not file.is_file() for file in files):
                    continue
                if not self.version_re.fullmatch(files[0].read_text().strip()):
                    continue
                identity = read_identity(product, workdir)
                if identity and identity[0] == project:
                    paths.add(workdir)
            except (OSError, ValueError):
                # Compose labels can belong to unrelated projects or stale paths.
                continue
        if len(paths) > 1:
            raise ValueError(f"Deployment containers refer to different directories. Set {product.upper()}_WORKDIR to the intended deployment before opening the dashboard.")
        if paths:
            self.workdir = self.workdir_base = paths.pop()

    def add_service_links(self, entry, containers):
        """Products can attach links verified against Docker's live port mappings."""

    def __init__(self, workdir=None, *, workdir_env="WORKDIR"):
        product = self.catalog_class.product
        self.version_re = VERSIONS[product]
        self.feature_ids = [feature["id"] for feature in self.features]
        self.workdir_file = catalog_path(Path.home(), product).with_name("workdir.json") if workdir is None else None
        default = os.environ.get(workdir_env, str(Path.home() / DEFAULT_DIR[product]))
        self.workdir = selected_workdir(str(workdir) if workdir is not None else default)
        self.workdir_base = self.workdir
        self.catalog = self.catalog_class.in_directory(self.workdir.parent) if workdir is not None else self.catalog_class()
        saved = self.catalog.get_selected() if workdir is None else None
        if workdir is None and (saved or self.workdir_file.exists()):
            migrating = saved is None
            try:
                saved = saved or json.loads(self.workdir_file.read_text())
                saved_workdir = selected_workdir(saved["workdir"])
                saved_base = selected_workdir(saved["workdirBase"])
                if str(saved_workdir) != saved["workdir"]:
                    raise ValueError("The saved directory resolves to a different location.")
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ValueError(f"Cannot restore the deployment directory. Inspect {self.workdir_file}: {error}") from error
            if workdir_env not in os.environ or self.workdir in {saved_base, saved_workdir}:
                self.workdir, self.workdir_base = saved_workdir, saved_base
                self.catalog.select(str(saved_workdir), str(saved_base))
            else:
                self.catalog.remember(str(saved_workdir), str(saved_base))
            if migrating:
                self.workdir_file.rename(self.workdir_file.with_suffix(".json.migrated"))
        elif workdir is None and workdir_env not in os.environ and not self.workdir.exists():
            known = self.catalog.list()
            if known:
                self.workdir = selected_workdir(known[0]["workdir"])
                self.workdir_base = selected_workdir(known[0]["workdirBase"])
            else:
                self.discover_legacy()
        if self.workdir.exists():
            known = self.catalog.get(str(self.workdir))
            if known:
                self.workdir_base = selected_workdir(known["workdirBase"])
            if self.workdir_base == self.workdir:
                try:
                    version = (self.workdir / "VERSION").read_text().strip()
                    suffix = "_" + version.replace(".", "")
                    if self.version_re.fullmatch(version) and self.workdir.name.endswith(suffix) and len(self.workdir.name) > len(suffix):
                        self.workdir_base = selected_workdir(str(self.workdir)[:-len(suffix)])
                except OSError:
                    pass
            self.catalog.remember(str(self.workdir), str(self.workdir_base))
        self.registry = self.registry_class()
        self.instance_id = secrets.token_hex(8)
        self.csrf_token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.operation_lock = threading.Lock()
        self.job = None
        self.worker = None
        self.process = None
        self.stopping = threading.Event()
        self.exit_mode = "keep"
        self._shutdown_started = False

    def config(self):
        return {"csrfToken": self.csrf_token, "instanceId": self.instance_id,
                "workdir": str(self.workdir), "workdirBase": str(self.workdir_base),
                "features": self.features, "setups": self.setups, "exitMode": self.exit_mode,
                "envPath": str(self.workdir / ".env"), "registryUrl": self.registry_url,
                "requirements": self.requirements}

    def password(self, data):
        return self.read_password(data, self.account)

    def read_password(self, data, account, sources=None):
        with self.operation_lock:
            if data.get("workdir") != str(self.workdir):
                raise ValueError("The deployment directory changed. Refresh and try again.")
            if selected_workdir(str(self.workdir)) != self.workdir:
                raise ValueError("The deployment directory changed. Refresh and try again.")
            try:
                read_identity(self.catalog.product, self.workdir)
                for filename, pattern in sources or self.credential_sources():
                    path = self.workdir / filename
                    if path.is_symlink():
                        raise ValueError("The credentials file must not be a symbolic link.")
                    if not path.exists():
                        continue
                    matches = [match[1] for line in path.read_text().splitlines()
                               if (match := re.fullmatch(pattern, line))]
                    if len(matches) == 1 and matches[0].strip():
                        return {"password": matches[0]}
                    if matches:
                        break
            except (OSError, UnicodeError) as error:
                raise ValueError("Could not read this deployment's credentials. Check its .env file locally.") from error
            raise ValueError(f"The {account} password is not available yet. Wait for setup to finish and check .env.")

    def settings(self, data):
        value = data.get("exitMode")
        if not isinstance(value, str) or value not in {"keep", "stop", "delete", "delete-images"}:
            raise ValueError("Choose a supported exit mode.")
        if value in {"delete", "delete-images"} and data.get("confirmation") != "DELETE":
            raise ValueError("Type DELETE to confirm removal of this deployment and its data when exiting.")
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("The dashboard is shutting down.")
            self.check_cleanup_target(data)
            self.exit_mode = value
        return {"exitMode": value}

    def check_cleanup_target(self, data):
        if "workdir" in data and data["workdir"] != str(self.workdir):
            raise ValueError("The deployment directory changed. Review the current directory and try again.")

    def deployment(self, workdir=None, base=None):
        workdir = self.workdir if workdir is None else workdir
        try:
            version = (workdir / "VERSION").read_text().strip()
        except OSError:
            version = None
        marker = workdir / ".dashboard-incomplete"
        try:
            with open(marker, encoding="utf-8", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as saved:
                info = os.fstat(saved.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Invalid marker file")
                incomplete = saved.read().strip()
        except FileNotFoundError:
            incomplete = None
        except (OSError, ValueError):
            incomplete = "An incomplete deployment marker could not be read. Inspect the deployment files before continuing."
        setup = self.default_setup
        try:
            setup = (workdir / "SETUP").read_text().strip()
            if not any(item["id"] == setup for item in self.setups):
                raise ValueError("Unknown setup")
        except FileNotFoundError:
            pass  # Labs created before presets used the cluster setup.
        except (OSError, ValueError):
            setup = None
            incomplete = incomplete or "The deployment setup is unreadable or unsupported. Inspect the SETUP file before continuing."
        features = [feature for feature in self.feature_ids if (workdir / f"{feature}-compose.yml").is_file()]
        if workdir.exists() and (not version or not self.version_re.fullmatch(version) or "stack" not in features):
            incomplete = incomplete or "The deployment directory is incomplete. Inspect its files. To intentionally delete its data and rebuild, use Stop and delete in Monitor and wait for cleanup to finish."
        offset = None
        try:
            identity = read_identity(self.catalog.product, workdir)
            saved = self.catalog.get(str(workdir))
            offset = identity[1] if identity else saved["port_offset"] if saved else None
        except (OSError, ValueError) as error:
            incomplete = incomplete or str(error)
        return {"exists": workdir.exists(), "version": version if version and self.version_re.fullmatch(version) else None,
                "setup": setup, "features": features, "incomplete": incomplete, "workdir": str(workdir), "workdirBase": str(base or self.workdir_base),
                "ports": self.deployment_ports(offset, setup, features)}

    def remember_workdir(self, base, workdir):
        try:
            self.catalog.select(str(workdir), str(base))
        except (OSError, sqlite3.Error) as error:
            raise ValueError("Could not save the deployment directory. No deployment was started.") from error

    def deployments(self):
        return [self.deployment(Path(row["workdir"]), Path(row["workdirBase"])) for row in self.catalog.list()]

    def select(self, data):
        with self.operation_lock:
            self.check_idle()
            if "currentWorkdir" in data:
                self.check_cleanup_target({"workdir": data["currentWorkdir"]})
            workdir = selected_workdir(data.get("workdir"))
            row = next((row for row in self.catalog.list() if row["workdir"] == str(workdir)), None)
            if row is None:
                raise ValueError("Choose a saved deployment from the list.")
            base = selected_workdir(row["workdirBase"])
            self.remember_workdir(base, workdir)
            with self.lock:
                if self.stopping.is_set():
                    raise ValueError("The dashboard is shutting down.")
                self.workdir, self.workdir_base = workdir, base
                self.exit_mode = "keep"
                self.job = None
            return self.config()

    def project(self, workdir=None):
        workdir = self.workdir if workdir is None else workdir
        identity = read_identity(self.catalog.product, workdir)
        row = self.catalog.get(str(workdir))
        if row and row["project"]:
            if identity and identity != (row["project"], row["port_offset"]):
                raise ValueError("The saved Docker project changed. Inspect the deployment files before continuing.")
            if row["initialized"] == 0 and identity is None:
                return None
            return row["project"]
        if identity:
            return identity[0]
        return PROJECT_PREFIX[self.catalog.product] + "_uncreated_" + hashlib.sha256(str(workdir).encode()).hexdigest()[:12]

    def containers(self, all_deployments=False):
        try:
            command = ["docker", "ps", "-a", "--filter"]
            output_format = "{{json .}}"
            if all_deployments:
                command.append("label=com.docker.compose.project")
                output_format = ('{"container":{{json .}},"project":{{json (.Label "com.docker.compose.project")}},'
                                 '"workdir":{{json (.Label "com.docker.compose.project.working_dir")}},'
                                 '"service":{{json (.Label "com.docker.compose.service")}}}')
            else:
                project = self.project()
                if project is None:
                    return {"available": True, "error": None}, []
                command.extend(["label=com.docker.compose.project=" + project, "--filter",
                                "label=com.docker.compose.project.working_dir=" + str(self.workdir)])
            result = subprocess.run([*command, "--format", output_format], capture_output=True, text=True, timeout=10, check=False)
            if result.returncode:
                return {"available": False, "error": docker_diagnostic(safe_log(result.stderr) or "Docker is unavailable.")}, []
            containers = []
            for line in result.stdout.splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                row = record["container"] if all_deployments else record
                if all_deployments:
                    if any(not isinstance(record[key], str) for key in ("project", "workdir", "service")):
                        raise ValueError("Docker returned invalid deployment labels.")
                    service = record["service"]
                else:
                    labels = dict(pair.split("=", 1) for pair in row.get("Labels", "").split(",") if "=" in pair)
                    service = labels.get("com.docker.compose.service", "")
                health_match = re.search(r"\((healthy|unhealthy|health: starting)\)", row.get("Status", ""))
                container = {"id": row["ID"], "name": row.get("Names", ""), "image": row.get("Image", ""), "state": row.get("State", ""),
                             "status": row.get("Status", ""), "health": health_match.group(1).replace("health: ", "") if health_match else "",
                             "ports": row.get("Ports", ""), "service": service}
                if any(not isinstance(value, str) for value in container.values()):
                    raise ValueError("Docker returned invalid container information.")
                if all_deployments:
                    container.update(project=record["project"], workdir=record["workdir"])
                containers.append(container)
            return {"available": True, "error": None}, containers
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"available": False, "error": docker_diagnostic(safe_log(str(error)))}, []
        except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as error:
            return {"available": False, "error": safe_log(str(error))}, []

    def images(self):
        try:
            result = subprocess.run(["docker", "image", "ls", "--format", "{{json .}}"],
                                    capture_output=True, text=True, timeout=10, check=False)
            if result.returncode:
                return {"docker": {"available": False, "error": docker_diagnostic(safe_log(result.stderr) or "Docker is unavailable.")}, "images": []}
            images = {}
            for line in result.stdout.splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                image = {"repository": row["Repository"], "tag": row["Tag"], "id": row["ID"], "size": row["Size"]}
                if any(not isinstance(value, str) for value in image.values()):
                    raise ValueError("Docker returned invalid image information.")
                if image["repository"] in self.repositories:
                    images[(image["repository"], image["tag"], image["id"])] = image
            return {"docker": {"available": True, "error": None}, "images": [images[key] for key in sorted(images)]}
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"docker": {"available": False, "error": docker_diagnostic(safe_log(str(error)))}, "images": []}
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            return {"docker": {"available": False, "error": safe_log(str(error))}, "images": []}

    def status(self):
        with self.operation_lock:
            docker, snapshot = self.containers(all_deployments=True)
            groups = {}
            for container in snapshot:
                groups.setdefault((container["project"], container["workdir"]), []).append(container)
            deployment, deployments = self.deployment(), self.deployments()
            containers = []
            for entry in [*deployments, deployment]:
                entry["runtimeStatus"] = "UNKNOWN"
                if not docker["available"]:
                    continue
                try:
                    project = self.project(Path(entry["workdir"]))
                except (OSError, sqlite3.Error, ValueError) as error:
                    if entry is deployment:
                        docker = {"available": False, "error": safe_log(str(error))}
                    continue
                scoped = groups.get((project, entry["workdir"]), [])
                entry["runtimeStatus"] = deployment_status(scoped, self.one_shot_services) if entry["exists"] or scoped else None
                self.add_service_links(entry, scoped)
                if entry is deployment:
                    containers = scoped
            with self.lock:
                job = copy.deepcopy(self.job)
                exit_mode = self.exit_mode
            return {"instanceId": self.instance_id, "exitMode": exit_mode, "docker": docker, "deployment": deployment,
                    "deployments": deployments, "containers": containers, "job": job}

    def deployment_target(self, data):
        version = data.get("version")
        setup = data.get("setup", self.default_setup)
        features = self.selected_features(data.get("features"), setup)
        if not self.compatible(version, features, setup):
            raise ValueError("That version is not compatible with the selected setup and components.")
        if not isinstance(data.get("create", False), bool):
            raise ValueError("Choose whether to create a new deployment.")
        self.check_idle()
        if "currentWorkdir" in data:
            self.check_cleanup_target({"workdir": data["currentWorkdir"]})
        deployment = self.deployment()
        base = selected_workdir(data.get("workdir", str(self.workdir_base)))
        workdir = self.workdir
        if deployment["exists"] and not data.get("create"):
            if base != self.workdir_base:
                raise ValueError("The existing deployment keeps its directory. Clean it up before choosing a new directory.")
        else:
            suffix = "_" + version.replace(".", "")
            workdir = selected_workdir(str(base) if base.name.endswith(suffix) else str(base) + suffix)
            if base == workdir and len(base.name) > len(suffix):
                base = selected_workdir(str(base)[:-len(suffix)])
            if not data.get("create") and self.containers()[1]:
                raise ValueError("Deployment containers already exist. Reconnect to their deployment directory before creating a new lab.")
            deployment = self.deployment(workdir)
            if data.get("create") and deployment["exists"]:
                raise ValueError("That deployment directory already exists. Select it from the list or choose another base directory.")
            if deployment["incomplete"]:
                raise ValueError("The selected deployment directory already exists and is incomplete. Choose an unused directory or inspect its files before continuing.")
        if deployment["incomplete"]:
            raise ValueError(deployment["incomplete"])
        if deployment["exists"] and deployment["version"] != version:
            raise ValueError("The existing deployment has a different or unreadable version. Clean it up before choosing a new version.")
        if deployment["exists"] and deployment["setup"] != setup:
            raise ValueError("The existing deployment has a different setup. Clean it up before choosing a new setup.")
        if deployment["exists"] and "stack" not in deployment["features"]:
            raise ValueError("The deployment directory is incomplete. Inspect it and clean it up before deploying again.")
        if not self.compatible(version, self.selected_features(features + deployment["features"], setup), setup):
            raise ValueError(self.component_conflict)
        return version, setup, features, base, workdir, deployment

    def preview_deployment(self, data):
        with self.operation_lock:
            version, setup, features, base, workdir, deployment = self.deployment_target(data)
            if deployment["exists"]:
                raise ValueError("Select New deployment to review a separate version and directory.")
            try:
                _, offset = self.catalog.preview(str(workdir), version)
            except (OSError, sqlite3.Error) as error:
                raise ValueError("Could not check deployment ports. No deployment was started.") from error
            return {"version": version, "setup": setup, "workdir": str(workdir), "workdirBase": str(base),
                    "currentWorkdir": str(self.workdir), "portOffset": offset, "ports": self.deployment_ports(offset, setup, features)}

    def deployment_commands(self, version, setup, pending):
        preset = [setup] if setup != self.default_setup else []
        return [(feature, ["bash", str(self.root / "script.sh"), feature, version,
                           *(preset if feature == "stack" else [])]) for feature in pending]

    def deploy(self, data):
        with self.operation_lock:
            version, setup, features, base, workdir, deployment = self.deployment_target(data)
            catalog = self.registry.versions(features, **({"setup": setup} if setup != self.default_setup else {}))
            if version not in catalog["versions"]:
                raise ValueError("The selected version is not available for every component. Refresh versions and try again.")
            pending = [feature for feature in features if feature not in deployment["features"]]
            commands = self.deployment_commands(version, setup, pending)
            if not commands:
                raise ValueError("Every selected component is already configured.")
            if self.workdir.exists() and self.workdir != workdir:
                self.catalog.remember(str(self.workdir), str(self.workdir_base))
            if not deployment["exists"]:
                if "portOffset" in data and type(data["portOffset"]) is not int:
                    raise ValueError("Check deployment ports again before creating the deployment.")
                try:
                    self.catalog.reserve(str(workdir), version, expected_offset=data.get("portOffset"))
                except (OSError, sqlite3.Error) as error:
                    raise ValueError("Could not save the deployment directory or reserve host ports. No deployment was started.") from error
            else:
                self.catalog.check_activation(workdir)
            self.remember_workdir(base, workdir)
            with self.lock:
                if self.stopping.is_set():
                    raise ValueError("The dashboard is shutting down.")
                if self.workdir != workdir:
                    self.exit_mode = "keep"
                self.workdir_base, self.workdir = base, workdir
            return self.start_job(commands)

    def action(self, data):
        action = data.get("action")
        if not isinstance(action, str) or action not in {"start", "stop", "restart", "delete", "delete-images"}:
            raise ValueError("Choose a supported deployment action.")
        destructive = action in {"delete", "delete-images"}
        container_id = data.get("containerId")
        if "containerId" in data:
            if not isinstance(container_id, str) or not re.fullmatch(r"[a-f0-9]{12,64}", container_id):
                raise ValueError("Choose a valid container identifier.")
            if destructive:
                raise ValueError("Individual containers support only start, stop and restart.")
        if destructive and data.get("confirmation") != "DELETE":
            raise ValueError("Type DELETE to confirm immediate removal of this deployment and its data.")
        with self.operation_lock:
            self.check_idle()
            self.check_cleanup_target(data)
            if destructive and selected_workdir(str(self.workdir)) != self.workdir:
                raise ValueError("The deployment directory now resolves to a different location. Inspect it before cleanup.")
            docker, containers = self.containers()
            if not docker["available"]:
                raise ValueError(docker["error"])
            if container_id is not None:
                containers = [container for container in containers if container["id"] == container_id]
                if not containers:
                    raise ValueError("The selected container is no longer available in this deployment. Refresh and try again.")
                if action != "stop" and containers[0]["service"] in self.one_shot_services:
                    raise ValueError("One-shot setup containers cannot be started or restarted.")
            if destructive or action == "stop":
                targets = containers if action == "stop" else [container for container in containers if container["state"] in {"running", "restarting", "paused"}]
                commands = self.stop_commands(targets)
                if destructive:
                    commands.append((action, ["bash", str(self.root / "script.sh"), "cleanup"] + (["--images"] if action == "delete-images" else [])))
                if not commands:
                    raise ValueError("No deployment containers are available for this action.")
                return self.start_job(commands)
            targets = [container["id"] for container in containers if container["service"] not in self.one_shot_services]
            if not targets:
                raise ValueError("No deployment containers are available for this action.")
            if any(not re.fullmatch(r"[a-f0-9]{12,64}", target) for target in targets):
                raise ValueError("Docker returned an invalid container identifier.")
            self.catalog.check_activation(self.workdir)
            commands = [(action, ["docker", action, *targets])]
            return self.start_job(commands)

    def check_idle(self):
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("The dashboard is shutting down.")
            if self.job and self.job["status"] == "running":
                raise ValueError("A deployment action is already running.")

    def start_job(self, commands):
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("The dashboard is shutting down.")
            self.job = {"id": secrets.token_hex(8), "status": "running", "phase": "queued", "feature": commands[0][0], "startedAt": now(), "finishedAt": None, "logs": [], "error": None}
            result = copy.deepcopy(self.job)
            self.worker = threading.Thread(target=self.run_job, args=(commands,), daemon=True)
            self.worker.start()
        return {"job": result}

    def append_log(self, line):
        line = safe_log(line)
        if not line:
            return
        with self.lock:
            logs = self.job["logs"]
            if not logs or logs[-1] != line:
                logs.append(line)
                del logs[:-200]
            if "Pulling " in line or "Pull complete" in line or "Downloading" in line:
                self.job["phase"] = "installing"
            elif "Starting" in line or "Creating" in line or "Deploying" in line:
                self.job["phase"] = "deploying"
            elif "Checking" in line or "Setting" in line or "Created" in line:
                self.job["phase"] = "configuring"

    def run_job(self, commands):
        failures = []
        try:
            for feature, command in commands:
                with self.lock:
                    if self.stopping.is_set():
                        raise RuntimeError("Dashboard exited; the deployment action was interrupted.")
                    self.job["feature"] = feature
                    self.job["phase"] = {"start": "starting", "unpause": "stopping", "stop": "stopping", "restart": "restarting", "delete": "cleaning", "delete-images": "cleaning"}.get(feature, "deploying")
                if feature in self.feature_ids and self.workdir.exists():
                    self.mark_incomplete(", ".join([*failures, feature]))
                self.append_log(f"Running {feature}…")
                environment = dict(os.environ, TERM="dumb", NO_COLOR="1", WORKDIR=str(self.workdir))
                with self.lock:
                    if self.stopping.is_set():
                        raise RuntimeError("Dashboard exited; the deployment action was interrupted.")
                    process = subprocess.Popen(command, cwd=self.root, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                               stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                               start_new_session=True)
                    self.process = process
                try:
                    with process:
                        for line in iter(lambda: process.stdout.readline(4096), ""):
                            self.append_log(line)
                        if self.stopping.is_set():
                            raise RuntimeError("Dashboard exited; the deployment action was interrupted.")
                        # Still attempt a graceful stop if unpausing failed.
                        if process.wait() and feature != "unpause":
                            error = f"{feature} failed (exit {process.returncode}). Review the activity log and the deployment files before retrying."
                            if feature == "stack" or feature not in self.feature_ids:
                                raise RuntimeError(error)
                            failures.append(feature)
                            self.append_log(error + " Continuing with any remaining selected components.")
                finally:
                    with self.lock:
                        self.process = None
            error = None
            if failures:
                error = f"Deployment finished with failed components: {', '.join(failures)}. Review the activity log and deployment files before retrying."
                self.append_log(error)
            with self.lock:
                if self.stopping.is_set():
                    raise RuntimeError("Dashboard exited; the deployment action was interrupted.")
                if commands[-1][0] in self.feature_ids and self.workdir.exists():
                    if failures:
                        self.mark_incomplete(", ".join(failures))
                    else:
                        (self.workdir / ".dashboard-incomplete").unlink(missing_ok=True)
                self.job.update(status="failed" if failures else "succeeded", phase="failed" if failures else "completed", finishedAt=now(), error=error)
        except (OSError, RuntimeError) as error:
            if feature in self.feature_ids and self.workdir.exists():
                try:
                    self.mark_incomplete(", ".join(dict.fromkeys([*failures, feature])))
                except OSError as marker_error:
                    self.append_log(f"Could not save the incomplete deployment marker: {marker_error}")
            self.append_log(str(error))
            with self.lock:
                self.job.update(status="failed", phase="interrupted" if self.stopping.is_set() else "failed", finishedAt=now(), error=safe_log(str(error)))

    @staticmethod
    def stop_commands(containers):
        targets = [container["id"] for container in containers]
        if any(not re.fullmatch(r"[a-f0-9]{12,64}", target) for target in targets):
            raise ValueError("Docker returned an invalid container identifier.")
        paused = [container["id"] for container in containers if container["state"] == "paused"]
        commands = [("unpause", ["docker", "unpause", *paused])] if paused else []
        if targets:
            commands.append(("stop", ["docker", "stop", "--time", "10", *targets]))
        return commands

    def stop_containers(self):
        docker, containers = self.containers()
        if not docker["available"]:
            raise RuntimeError(docker["error"])
        try:
            commands = self.stop_commands([container for container in containers if container["state"] in {"running", "restarting", "paused"}])
        except ValueError as error:
            raise RuntimeError(str(error)) from error
        for feature, command in commands:
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=10 if feature == "unpause" else 30, check=False)
            except (OSError, subprocess.TimeoutExpired):
                if feature == "unpause":
                    continue  # Still attempt to stop every active container if unpause fails.
                raise
            if result.returncode and feature != "unpause":
                raise RuntimeError(safe_log(result.stderr) or "Docker could not stop all deployment containers.")

    def cleanup_deployment(self, remove_images=False):
        try:
            if selected_workdir(str(self.workdir)) != self.workdir:
                raise ValueError("The deployment directory now resolves to a different location.")
        except ValueError as error:
            raise RuntimeError(f"Refusing deployment cleanup: {error}") from error
        command = ["bash", str(self.root / "script.sh"), "cleanup"]
        if remove_images:
            command.append("--images")
        timed_out = False
        with subprocess.Popen(command, cwd=self.root, env=dict(os.environ, TERM="dumb", NO_COLOR="1", WORKDIR=str(self.workdir)),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", start_new_session=True) as process:
            try:
                output, _ = process.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                output, _ = process.communicate()
        for line in output.splitlines():
            line = safe_log(line)
            if line:
                print(line, flush=True)
        if timed_out:
            raise RuntimeError("Deployment cleanup timed out and was interrupted. Review remaining resources before retrying.")
        if process.returncode:
            raise RuntimeError("Deployment cleanup failed. Review the output above for removed and remaining resources before retrying.")

    def shutdown(self):
        with self.lock:
            self.stopping.set()
            if self._shutdown_started:
                return
            self._shutdown_started = True
            process, worker = self.process, self.worker
            exit_mode = self.exit_mode
        success = True
        if process:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError as error:
                print(f"Could not interrupt the deployment action: {safe_log(str(error))}", file=sys.stderr, flush=True)
                success = False
        if worker:
            worker.join(timeout=5)
        if process:
            # The shell can exit before children that still hold its output pipe.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as error:
                print(f"Could not terminate the deployment action: {safe_log(str(error))}", file=sys.stderr, flush=True)
                success = False
        if worker and worker.is_alive():
            worker.join(timeout=5)
            if worker.is_alive():
                print("The deployment action did not finish shutting down.", file=sys.stderr, flush=True)
                success = False
        if exit_mode in {"delete", "delete-images"} and not success:
            print("Deployment cleanup skipped because its active action could not be stopped safely.", file=sys.stderr, flush=True)
            return False
        if exit_mode != "keep":
            try:
                self.stop_containers()
                if exit_mode == "stop":
                    print("Deployment containers stopped; files and data kept.", flush=True)
                else:
                    self.cleanup_deployment(remove_images=exit_mode == "delete-images")
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                print(f"Dashboard port released, but exit cleanup did not finish: {safe_log(str(error))}", file=sys.stderr, flush=True)
                return False
        return success

    def mark_incomplete(self, feature):
        private_write(
            self.workdir / ".dashboard-incomplete",
            f"Setup for {feature} is unfinished. Inspect the activity log and deployment files. To intentionally delete its data and rebuild, use Stop and delete in Monitor and wait for cleanup to finish.\n")
