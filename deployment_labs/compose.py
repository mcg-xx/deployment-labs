"""Shared local Compose tooling for the Python deployment scripts."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .catalog import DEFAULT_DIR, canonical_path, read_identity
from .diagnostics import docker_diagnostic
from .files import IMAGE_ID, private_write, read_image_receipt, write_image_receipt


def write_compose(path, config):
    private_write(path, json.dumps(config, indent=2) + "\n")


def deployment_path(product, version=None):
    explicit = os.environ.get("WORKDIR")
    if explicit is None:
        if version is None:
            raise ValueError("Provide a version or an explicit WORKDIR for cleanup.")
        explicit = str(Path.home() / (DEFAULT_DIR[product] + "_" + version.replace(".", "")))
    if any(part in {".", ".."} for part in explicit.split("/")):
        raise ValueError("The deployment directory must not contain . or .. components.")
    path = Path(canonical_path(explicit))
    home = Path.home().resolve()
    if path == home or path in home.parents:
        raise ValueError("The deployment directory cannot be the home directory or one of its ancestors.")
    if path.exists() and not path.is_dir():
        raise ValueError("The deployment path is not a directory.")
    return path


def run(command, *, cwd=None, timeout=60, capture=True, env=None):
    try:
        result = subprocess.run(command, cwd=cwd, text=True, capture_output=capture, timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(docker_diagnostic(f"Could not run {' '.join(command[:2])}. Check that Docker is installed and running.")) from error
    if result.returncode:
        # Commands never carry secrets; avoid echoing generated Compose content from diagnostics.
        message = f"{' '.join(command[:3])} failed (exit {result.returncode}). Check Docker and the deployment activity log."
        raise RuntimeError(docker_diagnostic(message) if command[:2] == ["docker", "info"] else message)
    return result.stdout.strip() if capture else ""


def container_images(containers, run):
    if not containers or any(not re.fullmatch(r"[a-f0-9]{12,64}", identifier) for identifier in containers):
        raise ValueError("Docker did not return valid deployment container identifiers.")
    images = run(["docker", "inspect", "--format", "{{.Image}}", *containers]).splitlines()
    if len(images) != len(containers) or any(not IMAGE_ID.fullmatch(image) for image in images):
        raise ValueError("Docker returned incomplete or invalid container image identifiers.")
    return set(images)


def compose_command():
    for command in (["docker", "compose"], ["docker-compose"]):
        try:
            result = subprocess.run([*command, "version"], capture_output=True, timeout=15, check=False)
            if result.returncode == 0:
                return command
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise RuntimeError(docker_diagnostic("Docker Compose is unavailable. Install docker compose or docker-compose."))


def prepare_directory(catalog, workdir, version, run):
    """Claim an unused project before writing the first private lab file."""
    project, offset = catalog.reserve(str(workdir), version)
    for kind in ("container", "network", "volume"):
        flags = ["-a", "-q"] if kind == "container" else ["-q"]
        if run(["docker", kind, "ls", *flags, "--filter", f"label=com.docker.compose.project={project}"]):
            raise ValueError("Docker resources already exist for this deployment identity. Inspect them before creating the lab.")
    workdir.parent.mkdir(parents=True, exist_ok=True)
    workdir.mkdir(mode=0o700)
    private_write(workdir / "PRODUCT", catalog.product + "\n")
    catalog.mark_initialized(workdir, project, offset)
    return project, offset


def record_images(workdir, project, run):
    containers = run(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}",
                      "--filter", f"label=com.docker.compose.project.working_dir={workdir}"]).split()
    write_image_receipt(workdir / ".deployment-images", container_images(containers, run))


def cleanup(catalog, workdir, version, images, run):
    """Verify ownership before removing containers, networks, volumes or files."""
    product = catalog.product
    catalog.check_cleanup(str(workdir))
    row = catalog.get(str(workdir))
    if not workdir.exists():
        if not row or not row["project"]:
            catalog.forget(str(workdir))
            print("No deployment directory exists.", flush=True)
            return
        identity = None
    else:
        marker = workdir / "PRODUCT"
        if marker.is_symlink() or not marker.is_file() or marker.read_text().strip() != product:
            raise ValueError(f"Refusing cleanup: this is not a {product.capitalize()} lab directory.")
        identity = read_identity(product, workdir)
    if identity is None and row and row["initialized"] == 0:
        catalog.forget(workdir, reservation_only=True)
        print("Released the unused deployment reservation. Docker resources and files were kept.", flush=True)
        return
    disk_identity = identity
    if identity is None:
        if not row or not row["project"]:
            raise ValueError("Refusing cleanup: the partial deployment has no catalog identity.")
        identity = row["project"], row["port_offset"]
    if row and row["project"] and identity != (row["project"], row["port_offset"]):
        raise ValueError("Refusing cleanup: the deployment identity differs from its catalog reservation.")
    with catalog.connection() as database:
        catalog.check_identity(database, str(workdir), *identity)
    project, _ = identity
    if version is not None and (workdir / "VERSION").exists() and (workdir / "VERSION").read_text().strip() != version:
        raise ValueError("The requested cleanup version does not match this deployment.")
    containers = run(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"]).split()
    if any(not re.fullmatch(r"[a-f0-9]{12,64}", value) for value in containers):
        raise ValueError("Docker returned an invalid container identifier.")
    if containers:
        owners = run(["docker", "inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', *containers]).splitlines()
        if len(owners) != len(containers) or any(owner != str(workdir) for owner in owners):
            raise ValueError("Refusing cleanup: a container with this project name belongs to another directory.")
    networks = run(["docker", "network", "ls", "-q", "--filter", f"label=com.docker.compose.project={project}"]).split()
    volumes = run(["docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={project}"]).split()
    if any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value) for value in networks + volumes):
        raise ValueError("Docker returned an invalid network or volume identifier.")
    if row and row["project"] and row["initialized"] != 1:
        if disk_identity or containers:
            # Preserve verified ownership if cleanup removes containers but later fails on a volume.
            catalog.mark_initialized(workdir, *identity)
        elif networks or volumes or workdir.exists():
            raise ValueError("Refusing cleanup: the legacy catalog reservation cannot establish ownership of the remaining files or Docker resources.")
    image_ids = set()
    if images:
        if containers:
            image_ids = container_images(containers, run)
        receipt = workdir / ".deployment-images"
        image_ids.update(read_image_receipt(receipt, product))
        if not image_ids and receipt.exists():
            print("Kept the image because the legacy receipt contains only a tag and no deployment container identifies it.", flush=True)
        if containers and workdir.exists():
            # Save the evidence before removing the containers so cleanup can be retried.
            write_image_receipt(receipt, image_ids)
        if image_ids:
            image_ids.intersection_update(run(["docker", "image", "ls", "-a", "-q", "--no-trunc"]).split())
    if containers:
        run(["docker", "stop", "--time", "30", *containers], timeout=120)
        run(["docker", "rm", *containers])
    if networks:
        run(["docker", "network", "rm", *networks])
    if volumes:
        run(["docker", "volume", "rm", *volumes])
    for image in sorted(image_ids):
        if run(["docker", "ps", "-aq", "--filter", f"ancestor={image}"]):
            print(f"Kept a {product.capitalize()} image used by another container.", flush=True)
        else:
            run(["docker", "image", "rm", image])
    if workdir.exists():
        shutil.rmtree(workdir)
    catalog.forget(str(workdir))
    print(f"Removed {product.capitalize()} deployment: {workdir}", flush=True)
