"""Keycloak catalog for the dashboard and CLI."""

from pathlib import Path
import sys

if not __package__ or __package__ == "ui":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from deployment_labs import catalog


BASE_PORTS = catalog.BASE_PORTS["keycloak"]


def read_identity(workdir):
    return catalog.read_identity("keycloak", workdir)


class Catalog(catalog.Catalog):
    product = "keycloak"


if __name__ == "__main__":
    raise SystemExit(catalog.main(Catalog()))
