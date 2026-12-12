"""Coordinate host ports and deployment ownership across both product catalogs."""

import argparse
from contextlib import contextmanager, ExitStack
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys

from .diagnostics import docker_diagnostic

BASE_PORTS = {
    "cribl": (9000, 9001, 9010, 9011, 9012, 9013, 9420, 9421, 9514, 8088),
    "elastic": (9200, 9201, 9301, 5601, 8220, 8200, 9000, 3002, 389),
}
PROJECT_PREFIX = {"cribl": "cribl", "elastic": "es"}
DEFAULT_DIR = {"cribl": "cribl-lab", "elastic": "elasticstack"}
PEER = {"cribl": "elastic", "elastic": "cribl"}
VERSIONS = {
    "cribl": re.compile(r"[4-9]\.[0-9]{1,2}\.[0-9]{1,2}"),
    "elastic": re.compile(r"[6-9]\.[0-9]{1,2}\.[0-9]{1,2}"),
}
OFFSETS = range(0, 56001, 100)
FIELDS = "workdir, workdirBase, project, port_offset"


def catalog_path(home, product):
    return home / ".config" / f"{product}-deployment-lab" / "deployments.sqlite3"


def host_ports(product, offset):
    if type(offset) is not int or offset not in OFFSETS:
        raise ValueError(f"Invalid saved port offset in the {product.capitalize()} catalog.")
    return {port + offset for port in BASE_PORTS[product]}


def canonical_path(value):
    value = os.fspath(value)
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 for char in value):
        raise ValueError("The deployment directory must be an absolute path.")
    path = Path(value).expanduser()
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("The deployment directory must be an absolute path, not a symbolic link.")
    return str(path.resolve())


def read_identity(product, workdir):
    """Read only deployment identity; credentials and live state stay in WORKDIR."""
    workdir = Path(canonical_path(workdir))
    env_file = workdir / ".env"
    marker = workdir / "PRODUCT"
    if marker.is_symlink() or env_file.is_symlink():
        raise ValueError("Deployment metadata must not be a symbolic link.")
    if env_file.exists() and not env_file.is_file():
        raise ValueError("The deployment .env must be a regular file.")
    # Older Elastic deployments predate PRODUCT. Cribl has always written it.
    if marker.exists() or (product == "cribl" and any(
            (workdir / name).exists() for name in (".env", "VERSION", "stack-compose.yml"))):
        if not marker.is_file() or marker.read_text().strip() != product:
            label = "a Cribl" if product == "cribl" else "an Elastic"
            raise ValueError(f"This directory is not {label} lab. Choose a separate deployment directory.")
    try:
        lines = env_file.read_text().splitlines()
    except FileNotFoundError:
        if product == "elastic" and (workdir / "VERSION").is_file() and (workdir / "stack-compose.yml").is_file():
            return "es", 0
        return None
    values = {}
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key in {"COMPOSE_PROJECT_NAME", "PORT_OFFSET"}:
            if key in values:
                raise ValueError(f"Duplicate deployment identity in {env_file}.")
            values[key] = value.strip()
    project = values.get("COMPOSE_PROJECT_NAME", "es" if product == "elastic" else "")
    offset = values.get("PORT_OFFSET", "0" if product == "elastic" else "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project) or not re.fullmatch(r"[0-9]{1,5}", offset):
        raise ValueError(f"Invalid deployment identity in {env_file}.")
    offset = int(offset)
    if offset not in OFFSETS:
        raise ValueError(f"Invalid deployment port offset in {env_file}.")
    return project, offset


def ports_available(ports):
    try:
        with ExitStack() as sockets:
            for port in ports:
                connection = sockets.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                connection.bind(("0.0.0.0", port))
                if socket.has_ipv6:
                    try:
                        connection = sockets.enter_context(socket.socket(socket.AF_INET6, socket.SOCK_STREAM))
                        connection.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                        connection.bind(("::", port))
                    except OSError as error:
                        if error.errno not in {errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, errno.EPROTONOSUPPORT}:
                            raise
        return True
    except OSError:
        return False


def docker_reservations():
    """Include stopped containers: their configured forwarding must remain available."""
    try:
        result = subprocess.run(["docker", "ps", "-a", "--format", "{{.ID}}"],
                                capture_output=True, text=True, timeout=10, check=False)
        if result.returncode:
            raise ValueError(docker_diagnostic("Docker could not list existing deployments. Check Docker before creating another deployment."))
        identifiers = result.stdout.split()
        if not identifiers:
            return set(), set()
        result = subprocess.run(["docker", "inspect", "--format",
                                 '{{json .HostConfig.PortBindings}}\t{{json .NetworkSettings.Ports}}\t{{json .Config.Labels}}',
                                 *identifiers], capture_output=True, text=True, timeout=10, check=False)
        if result.returncode:
            raise ValueError(docker_diagnostic("Docker could not inspect existing port forwarding. Check Docker before creating another deployment."))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(docker_diagnostic("Docker could not list existing deployments and port forwarding. Check Docker before creating another deployment.")) from error
    try:
        lines = result.stdout.splitlines()
        if len(lines) != len(identifiers):
            raise ValueError("Incomplete container inspection")
        ports, legacy_paths = set(), set()
        for line in lines:
            configured, active, labels = [json.loads(value) or {} for value in line.split("\t")]
            for mappings in (configured, active):
                for bindings in mappings.values():
                    for binding in bindings or []:
                        if binding.get("HostPort"):
                            port = int(binding["HostPort"])
                            if not 0 <= port <= 65535:
                                raise ValueError("Invalid published port")
                            if port:
                                ports.add(port)
            project = labels.get("com.docker.compose.project", "")
            workdir = labels.get("com.docker.compose.project.working_dir")
            for product, prefix in PROJECT_PREFIX.items():
                if workdir and (project == prefix or project.startswith(prefix + "_")):
                    legacy_paths.add((product, workdir))
        return ports, legacy_paths
    except (TypeError, AttributeError, ValueError) as error:
        raise ValueError("Docker returned invalid port forwarding information. Check Docker before creating another deployment.") from error


class Catalog:
    """Keep product selections separate while serializing allocations across processes."""

    def __init__(self, path=None, *, peer_path=None):
        self.home = Path.home() if path is None else None
        self.peer = PEER[self.product]
        if self.home:
            self.path = catalog_path(self.home, self.product)
            self.peer_path = catalog_path(self.home, self.peer)
        else:
            self.path = Path(path)
            self.peer_path = Path(peer_path) if peer_path is not None else None

    @classmethod
    def in_directory(cls, directory):
        return cls(directory / f".{cls.product}-deployments.sqlite3",
                   peer_path=directory / f".{PEER[cls.product]}-deployments.sqlite3")

    @contextmanager
    def connection(self, path=None):
        path = self.path if path is None else path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.home is not None:
            path.parent.chmod(0o700)
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        database = sqlite3.connect(path, timeout=30)
        database.row_factory = sqlite3.Row
        try:
            if database.execute("PRAGMA user_version").fetchone()[0] == 0:
                database.execute("BEGIN IMMEDIATE")
                database.execute("""CREATE TABLE IF NOT EXISTS deployments (
                    workdir TEXT PRIMARY KEY,
                    workdirBase TEXT NOT NULL,
                    project TEXT UNIQUE,
                    port_offset INTEGER,
                    selected INTEGER NOT NULL DEFAULT 0 CHECK (selected IN (0, 1)),
                    CHECK ((project IS NULL) = (port_offset IS NULL))
                )""")
                # Older reservations have unknown ownership until verified from disk or Docker.
                if "initialized" not in {row["name"] for row in database.execute("PRAGMA table_info(deployments)")}:
                    database.execute("ALTER TABLE deployments ADD COLUMN initialized INTEGER CHECK (initialized IN (0, 1))")
                database.execute("CREATE UNIQUE INDEX IF NOT EXISTS selected_deployment ON deployments(selected) WHERE selected = 1")
                database.execute("PRAGMA user_version = 1")
                database.commit()
            yield database
            database.commit()
        except BaseException:
            database.rollback()
            raise
        finally:
            database.close()

    @contextmanager
    def transaction(self):
        # Always acquire Cribl first, even for an Elastic CLI invocation. Only the
        # requesting product writes rows. Keep both locks through its commit.
        paths = {self.product: self.path}
        if self.peer_path is not None:
            paths[self.peer] = self.peer_path
        with ExitStack() as stack:
            databases = {}
            for product, path in sorted(paths.items()):
                db = stack.enter_context(self.connection(path))
                db.execute("BEGIN IMMEDIATE")
                databases[product] = db
            peer = databases.get(self.peer)
            others = peer.execute(f"SELECT {FIELDS} FROM deployments").fetchall() if peer else []
            yield databases[self.product], others
            databases[self.product].commit()

    def list(self):
        with self.connection() as database:
            return [dict(row) for row in database.execute(f"SELECT {FIELDS} FROM deployments ORDER BY workdir")]

    def get_selected(self):
        with self.connection() as database:
            row = database.execute(f"SELECT {FIELDS} FROM deployments WHERE selected = 1").fetchone()
            return dict(row) if row else None

    def get(self, workdir):
        workdir = canonical_path(workdir)
        if not self.path.exists():
            return None
        with self.connection() as database:
            row = database.execute(f"SELECT {FIELDS}, initialized FROM deployments WHERE workdir = ?", (workdir,)).fetchone()
            return dict(row) if row else None

    def check_identity(self, database, workdir, project, offset):
        ports = host_ports(self.product, offset)
        for row in database.execute("SELECT workdir, project, port_offset FROM deployments WHERE project IS NOT NULL AND workdir != ?", (workdir,)):
            if project == row["project"] or ports & host_ports(self.product, row["port_offset"]):
                raise ValueError(f"Deployment identity or ports conflict with {row['workdir']}. Keep the existing deployment identity unchanged.")

    def check_catalog_location(self, workdir):
        for path in (self.path, self.peer_path):
            if path and path.resolve().is_relative_to(Path(workdir)):
                raise ValueError("The deployment directory must not contain the deployment catalog.")

    def check_peer(self, others, workdir, project, offset, *, check_ports=True):
        directory = Path(workdir)
        ports = host_ports(self.product, offset) if check_ports and offset is not None else set()
        for row in others:
            other = Path(row["workdir"])
            if directory == other or directory in other.parents or other in directory.parents:
                raise ValueError(f"Deployment directories must not contain one another or be shared with {self.peer.capitalize()}: {workdir} and {other}.")
            if row["project"] is None:
                continue
            if row["project"] == project:
                raise ValueError(f"The Docker project is already reserved by {self.peer.capitalize()} in {other}.")
            conflict = ports & host_ports(self.peer, row["port_offset"])
            if conflict:
                raise ValueError(f"Host port {min(conflict)} conflicts with a saved {self.peer.capitalize()} deployment in {other}. Choose a separate deployment.")

    def remember_in(self, database, others, workdir, base=None, *, activating=False):
        self.check_catalog_location(workdir)
        directory = Path(workdir)
        for registered in database.execute("SELECT workdir FROM deployments WHERE workdir != ?", (workdir,)):
            other = Path(registered["workdir"])
            if directory in other.parents or other in directory.parents:
                raise ValueError(f"Deployment directories must not contain one another: {workdir} and {other}.")
        row = database.execute(f"SELECT {FIELDS} FROM deployments WHERE workdir = ?", (workdir,)).fetchone()
        identity = read_identity(self.product, workdir)
        disk_initialized = 1 if identity is not None else None
        reserved = row and row["project"] is not None
        if reserved:
            saved = row["project"], row["port_offset"]
            if identity is not None and identity != saved:
                raise ValueError(f"The deployment identity in {workdir} differs from its reservation. Inspect its .env file.")
            identity = saved
        if identity is not None:
            self.check_identity(database, workdir, *identity)
        project, offset = identity or (None, None)
        # Pre-existing overlaps must remain selectable for inspection, stop and cleanup.
        self.check_peer(others, workdir, project, offset, check_ports=activating or not reserved)
        base = base if base is not None else row["workdirBase"] if row else workdir
        database.execute("""INSERT INTO deployments (workdir, workdirBase, project, port_offset, initialized) VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(workdir) DO UPDATE SET workdirBase = excluded.workdirBase,
                                project = excluded.project, port_offset = excluded.port_offset,
                                initialized = COALESCE(excluded.initialized, deployments.initialized)""",
                         (workdir, base, project, offset, disk_initialized))
        return {"workdir": workdir, "workdirBase": base, "project": project, "port_offset": offset}

    def remember(self, workdir, base):
        workdir, base = canonical_path(workdir), canonical_path(base)
        with self.transaction() as (database, others):
            return self.remember_in(database, others, workdir, base)

    def check_activation(self, workdir):
        """Check saved labs before start/restart or adding a service to an existing lab."""
        workdir = canonical_path(workdir)
        with self.transaction() as (database, others):
            self.remember_in(database, others, workdir, activating=True)

    def select(self, workdir, base):
        workdir, base = canonical_path(workdir), canonical_path(base)
        with self.transaction() as (database, others):
            row = self.remember_in(database, others, workdir, base)
            database.execute("UPDATE deployments SET selected = 0 WHERE selected = 1")
            database.execute("UPDATE deployments SET selected = 1 WHERE workdir = ?", (workdir,))
            return row

    def preview(self, workdir, version):
        return self.reserve(workdir, version, preview=True)

    def reserve(self, workdir, version, expected_offset=None, *, preview=False):
        if not isinstance(version, str) or not VERSIONS[self.product].fullmatch(version):
            raise ValueError(f"Choose a supported {self.product.capitalize()} version before reserving deployment ports.")
        if expected_offset is not None and (type(expected_offset) is not int or expected_offset not in OFFSETS):
            raise ValueError("Check deployment ports again before creating the deployment.")
        workdir = canonical_path(workdir)
        with self.transaction() as (database, others):
            try:
                return self.reserve_in(database, others, workdir, version, expected_offset)
            finally:
                if preview:
                    database.rollback()

    def legacy_labs(self, product, docker_paths):
        """Find pre-catalog deployments without ever reading a password into SQLite."""
        default = self.home / DEFAULT_DIR[product]
        candidates = {}
        if product == "elastic" or (default / "PRODUCT").is_file():
            candidates[str(default)] = str(default)
        legacy_file = catalog_path(self.home, product).with_name("workdir.json")
        if legacy_file.exists():
            try:
                saved = json.loads(legacy_file.read_text())
                candidates[canonical_path(saved["workdir"])] = canonical_path(saved["workdirBase"])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Cannot import legacy deployment directory from {legacy_file}.") from error
        for owner, value in docker_paths:
            if owner != product:
                continue
            path = canonical_path(value)
            directory = Path(path)
            if (directory / "VERSION").is_file() and (directory / "stack-compose.yml").is_file():
                version = (directory / "VERSION").read_text().strip()
                if VERSIONS[product].fullmatch(version):
                    candidates[path] = path.removesuffix("_" + version.replace(".", ""))
        for path, base in candidates.items():
            identity = read_identity(product, path)
            if identity is not None:
                yield {"workdir": canonical_path(path), "workdirBase": base, "project": identity[0], "port_offset": identity[1]}

    def reserve_in(self, database, others, workdir, version, expected_offset):
        existing = database.execute("SELECT 1 FROM deployments WHERE workdir = ?", (workdir,)).fetchone()
        base = workdir.removesuffix("_" + version.replace(".", ""))
        row = self.remember_in(database, others, workdir, None if existing else base, activating=True)
        if expected_offset is not None and row["port_offset"] is not None and row["port_offset"] != expected_offset:
            raise ValueError("The deployment ports have changed. Check ports again before creating the deployment.")
        if row["project"] is not None and read_identity(self.product, workdir) is not None:
            return row["project"], row["port_offset"]
        reserved_ports = set()
        if self.home is not None:
            reserved_ports, docker_paths = docker_reservations()
            others.extend(self.legacy_labs(self.peer, docker_paths))
            for lab in self.legacy_labs(self.product, docker_paths):
                path = lab["workdir"]
                known = database.execute("SELECT 1 FROM deployments WHERE workdir = ?", (path,)).fetchone()
                self.remember_in(database, others, path, None if known else lab["workdirBase"])
        project = row["project"] or "_".join((PROJECT_PREFIX[self.product], version.replace(".", ""), hashlib.sha256(workdir.encode()).hexdigest()[:12]))
        self.check_peer(others, workdir, project, row["port_offset"])
        for other in others:
            if other["port_offset"] is not None:
                reserved_ports.update(host_ports(self.peer, other["port_offset"]))
        for other in database.execute("SELECT port_offset FROM deployments WHERE port_offset IS NOT NULL AND workdir != ?", (workdir,)):
            reserved_ports.update(host_ports(self.product, other["port_offset"]))
        required_offset = row["port_offset"] if row["port_offset"] is not None else expected_offset
        for offset in OFFSETS if required_offset is None else [required_offset]:
            ports = host_ports(self.product, offset)
            if not ports.intersection(reserved_ports) and ports_available(ports):
                database.execute("""UPDATE deployments SET initialized = CASE WHEN project IS NULL THEN 0 ELSE initialized END,
                                    project = ?, port_offset = ? WHERE workdir = ?""", (project, offset, workdir))
                return project, offset
        if required_offset is not None:
            raise ValueError("The reviewed or reserved host ports are no longer available. Free those ports and check ports again before creating the deployment.")
        raise ValueError("No free port range is available for another deployment. Remove an unused deployment or free its host ports.")

    def mark_initialized(self, workdir, project, offset):
        with self.connection() as database:
            updated = database.execute("UPDATE deployments SET initialized = 1 WHERE workdir = ? AND project = ? AND port_offset = ?",
                                       (canonical_path(workdir), project, offset))
            if updated.rowcount != 1:
                raise ValueError("The deployment reservation changed. Check its directory and ports before continuing.")

    def forget(self, workdir, *, reservation_only=False):
        workdir = canonical_path(workdir)
        if not self.path.exists():
            return
        with self.connection() as database:
            if reservation_only:
                deleted = database.execute("DELETE FROM deployments WHERE workdir = ? AND initialized = 0", (workdir,))
                if deleted.rowcount != 1:
                    raise ValueError("The deployment reservation changed. Review the deployment before cleaning up.")
            else:
                database.execute("DELETE FROM deployments WHERE workdir = ?", (workdir,))

    def check_cleanup(self, workdir):
        workdir = canonical_path(workdir)
        self.check_catalog_location(workdir)
        # A copied .env may name a different project's Docker resources.
        identity = read_identity(self.product, workdir)
        if not self.path.exists() and not (self.peer_path and self.peer_path.exists()):
            return
        with self.transaction() as (database, others):
            for row in database.execute("SELECT workdir FROM deployments WHERE workdir != ?", (workdir,)):
                if Path(workdir) in Path(row["workdir"]).parents:
                    raise ValueError(f"Cannot clean up {workdir}: it contains another saved deployment, {row['workdir']}.")
            saved = database.execute("SELECT project, port_offset FROM deployments WHERE workdir = ?", (workdir,)).fetchone()
            if identity and saved and saved["project"] and identity != tuple(saved):
                raise ValueError("Refusing cleanup: the deployment identity differs from its catalog reservation.")
            project = identity[0] if identity else saved["project"] if saved else None
            owner = database.execute("SELECT workdir FROM deployments WHERE project = ? AND workdir != ?", (project, workdir)).fetchone()
            if owner:
                raise ValueError(f"Refusing cleanup: the Docker project conflicts with the deployment in {owner['workdir']}.")
            self.check_peer(others, workdir, project, None)


def main(catalog):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create-config")
    create.add_argument("workdir")
    create.add_argument("version")
    remove = actions.add_parser("remove")
    remove.add_argument("workdir")
    lookup = actions.add_parser("lookup")
    lookup.add_argument("workdir")
    initialize = actions.add_parser("mark-initialized")
    initialize.add_argument("workdir")
    initialize.add_argument("project")
    initialize.add_argument("offset", type=int)
    cleanup = actions.add_parser("check-cleanup")
    cleanup.add_argument("workdir")
    activate = actions.add_parser("check-activation")
    activate.add_argument("workdir")
    args = parser.parse_args()
    try:
        if args.action == "create-config":
            print(*catalog.reserve(args.workdir, args.version))
        elif args.action == "lookup":
            row = catalog.get(args.workdir)
            if row and row["project"] is not None:
                print(row["project"], row["port_offset"])
        elif args.action == "mark-initialized":
            catalog.mark_initialized(args.workdir, args.project, args.offset)
        elif args.action == "check-activation":
            catalog.check_activation(args.workdir)
        elif args.action == "check-cleanup":
            catalog.check_cleanup(args.workdir)
        else:
            catalog.forget(args.workdir)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not update deployment catalog: {error}", file=sys.stderr)
        return 1
    return 0
