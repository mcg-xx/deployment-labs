#!/usr/bin/env python3
"""Use the Cribl catalog with the shared deployment allocator."""

from pathlib import Path
import sys

if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deployment_labs import catalog


BASE_PORTS = catalog.BASE_PORTS["cribl"]


def read_identity(workdir):
    return catalog.read_identity("cribl", workdir)


class Catalog(catalog.Catalog):
    product = "cribl"


if __name__ == "__main__":
    raise SystemExit(catalog.main(Catalog()))
