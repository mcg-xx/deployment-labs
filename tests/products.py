"""Independent sample values for the same dashboard and catalog checks on both products."""

import http.client
import tempfile
import threading
from pathlib import Path

from deployment_labs.cribl.ui import deployments as cribl_deployments
from deployment_labs.cribl.ui import server as cribl_ui
from deployment_labs.elastic.ui import deployments as elastic_deployments
from deployment_labs.elastic.ui import server as elastic_ui
from deployment_labs.web import Server


class CriblProduct:
    ui = cribl_ui
    deployments = cribl_deployments
    product = "cribl"
    base = "cribl-lab"
    project = "cribl"
    worker = "worker1"
    addon = "edge"
    extra = "datagen"
    version = "4.15.2"
    suffix = "4152"
    next_version = "4.16.0"
    next_suffix = "4160"
    installed_version = "4.14.0"
    preview_version = "4.15.0"
    preview_suffix = "4150"

    @staticmethod
    def mark_legacy_lab(path):
        (path / "PRODUCT").write_text("cribl\n")


class ElasticProduct:
    ui = elastic_ui
    deployments = elastic_deployments
    product = "elastic"
    base = "elasticstack"
    project = "es"
    worker = "es01"
    addon = "fleet"
    extra = "monitor"
    version = "9.1.2"
    suffix = "912"
    next_version = "9.2.0"
    next_suffix = "920"
    installed_version = "9.0.0"
    preview_version = "9.1.2"
    preview_suffix = "912"

    @staticmethod
    def mark_legacy_lab(path):
        """Older Elastic deployments have no PRODUCT marker."""


class DashboardHTTP:
    """An ephemeral loopback server and a disposable catalog for each product suite."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.server = Server(0, {cls.product: cls.ui.Dashboard(Path(cls.temp.name) / cls.base)})
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, path, method="GET", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, f"/{self.product}{path}", body, headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()
