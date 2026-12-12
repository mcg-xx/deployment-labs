#!/usr/bin/env python3
"""Use the Elastic catalog with the shared deployment allocator."""

import argparse
from pathlib import Path
import sqlite3
import sys

if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deployment_labs import catalog
from deployment_labs.files import IMAGE_ID, read_image_receipt, write_image_receipt


BASE_PORTS = catalog.BASE_PORTS["elastic"]


def read_identity(workdir):
    return catalog.read_identity("elastic", workdir)


class Catalog(catalog.Catalog):
    product = "elastic"

    def cleanup_target(self, workdir, version=None):
        """Resolve the target before the CLI lists or removes any Docker resources."""
        self.check_cleanup(workdir)
        row = self.get(workdir)
        identity = read_identity(workdir)
        installed = workdir / "VERSION"
        stack = workdir / "stack-compose.yml"
        if installed.is_symlink() or stack.is_symlink():
            raise ValueError("Refusing cleanup through linked deployment files.")
        if version and installed.exists() and installed.read_text().strip() != version:
            raise ValueError("The requested cleanup version does not match this deployment.")
        if identity is None and row and row["initialized"] == 0:
            self.forget(workdir, reservation_only=True)
            return ("released",)
        if workdir.exists():
            # A generic .env or VERSION in an unrelated directory is insufficient.
            legacy = identity and installed.is_file() and catalog.VERSIONS["elastic"].fullmatch(installed.read_text().strip())
            partial = row and (workdir / ".dashboard-incomplete").is_file()
            if not (workdir / "PRODUCT").is_file() and not legacy and not partial:
                raise ValueError("Refusing cleanup: this directory has no verified Elastic deployment configuration.")
        if identity:
            if row and row["project"] and row["initialized"] != 1:
                self.mark_initialized(workdir, *identity)
            return "verified", *identity
        if row and row["project"]:
            # Older catalogs did not distinguish reservations from initialized labs.
            return ("verified" if row["initialized"] == 1 else "legacy"), row["project"], row["port_offset"]
        return ("partial" if workdir.exists() else "absent",)


def image_ids(args):
    """Merge actual image IDs from Docker with the lab's private receipt."""
    parser = argparse.ArgumentParser(description=image_ids.__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("ids", nargs="*")
    values = parser.parse_args(args)
    path = values.workdir / ".deployment-images"
    try:
        images = read_image_receipt(path, "elastic")
        if values.ids:
            if any(not IMAGE_ID.fullmatch(image) for image in values.ids):
                raise ValueError("Docker returned an invalid image identifier.")
            images.update(values.ids)
            if values.workdir.is_dir():
                write_image_receipt(path, images)
        if not images and path.exists():
            print("Kept images identified only by legacy tags.", file=sys.stderr)
        for image in sorted(images):
            print(image)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not verify the deployment images. {error}\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["image-ids"]:
        image_ids(sys.argv[2:])
    elif sys.argv[1:2] == ["cleanup-target"]:
        parser = argparse.ArgumentParser(description=Catalog.cleanup_target.__doc__)
        parser.add_argument("workdir", type=Path)
        parser.add_argument("version", nargs="?")
        args = parser.parse_args(sys.argv[2:])
        try:
            print(*Catalog().cleanup_target(args.workdir, args.version))
        except (OSError, ValueError, sqlite3.Error) as error:
            parser.exit(1, f"Could not verify the deployment. {error}\n")
    else:
        raise SystemExit(catalog.main(Catalog()))
