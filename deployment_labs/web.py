"""One loopback HTTP server for all deployment labs."""

import argparse
from contextlib import closing, ExitStack
import errno
from html import escape
import http.server
from importlib import import_module
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import sys
import threading
import urllib.parse

from .catalog import BASE_PORTS, catalog_path, host_ports


UI = Path(__file__).resolve().parent
PAGES = {"/", "/index.html", "/ports", "/images", "/activity"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".png": "image/png",
         ".svg": "image/svg+xml", ".gif": "image/gif"}


def product_module(name):
    if name not in BASE_PORTS:
        raise ValueError("Choose a supported product.")
    return import_module(f".{name}.ui.server", __package__)


def dashboard_page(product):
    """Render the common page without opening a deployment or contacting Docker."""
    module = product_module(product)
    page = module.PAGE
    fields = {key: escape(value) for key, value in page.items()}
    # Markup comes only from bundled product files.
    fields["brand_html"] = page["brand_html"]
    fields["default_setup"] = module.Dashboard.default_setup
    fields["product_nav"] = fields["product_page"] = fields["product_link"] = ""
    if hasattr(module, "WORKSPACE"):
        slug, label, symbol = map(escape, module.WORKSPACE)
        fields["product_nav"] = (f'<a class="nav-item" href="{slug}" data-navigation title="{label}">'
                                 f'<span aria-hidden="true">{symbol}</span> {label}</a>')
        fields["product_link"] = f'<a class="button secondary compact" href="{slug}" data-navigation>{label} →</a>'
        fields["product_page"] = (module.UI / f"{slug}.html").read_text(encoding="utf-8")
    return (UI / "dashboard.html").read_text(encoding="utf-8").format_map(fields).encode()


def check_dashboard_port(port):
    """Do not occupy a saved lab port while its containers are stopped."""
    for name in BASE_PORTS:
        path = catalog_path(Path.home(), name)
        if path.is_symlink():
            raise ValueError(f"The {name.capitalize()} catalog must not be a symbolic link.")
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                for offset, in db.execute("SELECT port_offset FROM deployments WHERE port_offset IS NOT NULL"):
                    if port in host_ports(name, offset):
                        raise ValueError(f"Port {port} is reserved by a saved {name.capitalize()} deployment. Choose another --port.")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "DeploymentLabs"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        pass

    def respond(self, status, data, content_type="application/json; charset=utf-8", *, location=None):
        body = json.dumps(data).encode() if content_type.startswith("application/json") else data
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # A tab can close or navigate away during a status or event poll.
            self.close_connection = True

    def trusted_request(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.respond(403, {"error": "Use the local dashboard URL."})
            return False
        origin = self.headers.get("Origin")
        if (origin and origin != "http://" + host) or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.respond(403, {"error": "Cross-origin requests are not allowed."})
            return False
        return True

    def serve_file(self, file):
        self.respond(200, file.read_bytes(), TYPES[file.suffix])

    def not_found(self):
        self.respond(404, {"error": "Not found."})

    def do_GET(self):
        if not self.trusted_request():
            return
        try:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path in {"/", "/index.html", "/chooser.css", "/dashboard.css", "/dashboard.js",
                               "/deployment-labs.png", "/favicon.png"}:
                self.serve_file(UI / (parsed.path[1:] or "index.html"))
                return
            product, slash, route = parsed.path[1:].partition("/")
            if product not in BASE_PORTS:
                return self.not_found()
            if not slash:
                return self.respond(308, b"", "text/plain", location=f"/{product}/")
            module = product_module(product)
            path = "/" + route
            if path in PAGES or (hasattr(module, "WORKSPACE") and route == module.WORKSPACE[0]):
                self.respond(200, dashboard_page(product), TYPES[".html"])
            elif path in {"/app.js", "/styles.css"} or path in module.PRODUCT_LOGOS:
                self.serve_file(module.UI / route)
            elif path in module.ARCHITECTURE_IMAGES:
                self.serve_file(module.ARCHITECTURE_IMAGES[path])
            elif path in {"/api/config", "/api/status", "/api/images", "/api/versions"}:
                dashboard = self.server.dashboard_for(product)
                if path == "/api/config":
                    result = dashboard.config()
                elif path == "/api/status":
                    result = dashboard.status()
                elif path == "/api/images":
                    result = dashboard.images()
                else:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                    setup = query.get("setup", [dashboard.default_setup])[0]
                    features = module.selected_features(query.get("features", ["stack"])[0].split(","), setup)
                    result = dashboard.registry.versions(features, query.get("refresh") == ["1"], **({"setup": setup} if setup != dashboard.default_setup else {}))
                self.respond(200, result)
            else:
                self.not_found()
        except ValueError as error:
            self.respond(400, {"error": str(error)})
        except (OSError, sqlite3.Error):
            self.respond(500, {"error": "Unable to read dashboard files."})

    def read_body(self):
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("Chunked requests are not supported.")
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise ValueError("Send application/json.")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192:
            raise ValueError("Request body must be between 1 and 8192 bytes.")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object.")
        return data

    def do_POST(self):
        if not self.trusted_request():
            return
        try:
            product, _, route = urllib.parse.urlsplit(self.path).path[1:].partition("/")
            if product not in BASE_PORTS or not route.startswith("api/"):
                return self.not_found()
            dashboard = self.server.dashboards.get(product)
            token = self.headers.get("X-CSRF-Token", "").encode()
            if dashboard is None or not secrets.compare_digest(token, dashboard.csrf_token.encode()):
                return self.respond(403, {"error": "Refresh this page before submitting an action."})
            data = self.read_body()
            if route == "api/shutdown":
                mode = self.server.prepare_exit(product, data)
                try:
                    self.respond(202, {"stopping": True, "exitMode": mode})
                finally:
                    self.server.request_shutdown()
                return
            if route == "api/container-action" and "containerId" not in data:
                raise ValueError("Choose a container to control.")
            actions = {
                "api/deploy": (202, dashboard.deploy),
                "api/deploy-preview": (200, dashboard.preview_deployment),
                "api/select": (200, dashboard.select),
                "api/password": (200, dashboard.password),
                "api/action": (202, dashboard.action),
                "api/container-action": (202, dashboard.action),
                "api/settings": (200, dashboard.settings),
                **dashboard.product_actions(),
            }
            if route not in actions:
                return self.not_found()
            status, action = actions[route]
            self.respond(status, action(data))
        except ValueError as error:
            self.respond(400, {"error": str(error)})
        except (OSError, sqlite3.Error):
            self.respond(500, {"error": "Unable to update the deployment catalog. No action was started."})


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    allow_reuse_port = False

    def __init__(self, port=8765, dashboards=None):
        self.dashboards = dict(dashboards or {})
        self.lock = threading.Lock()
        self._shutdown_requested = False
        super().__init__(("127.0.0.1", port), Handler)
        try:
            check_dashboard_port(self.server_port)
        except BaseException:
            self.server_close()
            raise

    def dashboard_for(self, product):
        with self.lock:
            if self._shutdown_requested:
                raise ValueError("The dashboard is shutting down.")
            if product not in self.dashboards:
                module = product_module(product)
                self.dashboards[product] = module.Dashboard(workdir_env=f"{product.upper()}_WORKDIR")
            return self.dashboards[product]

    def prepare_exit(self, product, data):
        # A browser can confirm an exit mode only for the product it is showing.
        with self.lock, ExitStack() as stack:
            for dashboard in self.dashboards.values():
                stack.enter_context(dashboard.lock)
            current = self.dashboards[product]
            if current.stopping.is_set():
                raise ValueError("The dashboard is shutting down.")
            if data.get("exitMode") != current.exit_mode:
                raise ValueError("The exit mode changed. Review the current exit setting before exiting.")
            current.check_cleanup_target(data)
            for name, dashboard in self.dashboards.items():
                if name != product and dashboard.job and dashboard.job["status"] == "running":
                    raise ValueError(f"{name.capitalize()} has an active job. Wait for it to finish before exiting the shared dashboard.")
            for name, dashboard in self.dashboards.items():
                if name != product:
                    dashboard.exit_mode = "keep"
                dashboard.stopping.set()
            return current.exit_mode

    def request_shutdown(self):
        if self._shutdown_requested:
            return
        self._shutdown_requested = True

        def stop():
            with self.lock:
                for dashboard in self.dashboards.values():
                    dashboard.stopping.set()
            self.shutdown()

        # shutdown() cannot run in the serve_forever thread, including signal handlers.
        threading.Thread(target=stop, daemon=True).start()

    def close_dashboards(self):
        success = True
        for dashboard in self.dashboards.values():
            if dashboard.shutdown() is False:
                success = False
        return success


def main(legacy_product=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local dashboard port (default 8765)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if legacy_product and "WORKDIR" in os.environ:
        os.environ.setdefault(f"{legacy_product.upper()}_WORKDIR", os.environ["WORKDIR"])
    try:
        server = Server(args.port)
    except (ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            parser.error(f"Port {args.port} is already in use. Open http://127.0.0.1:{args.port} and exit the existing dashboard, or choose another --port.")
        parser.error(str(error))

    previous_handlers = {}
    try:
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                number = getattr(signal, name)
                previous_handlers[number] = signal.signal(number, lambda signum, frame: server.request_shutdown())
        print(f"Deployment Labs: http://127.0.0.1:{args.port}", flush=True)
        print("Choose a product in your browser. Ctrl+C exits all dashboards and applies each product's exit setting.", flush=True)
        server.serve_forever()
    finally:
        server.server_close()
        try:
            success = server.close_dashboards()
        finally:
            for number, handler in previous_handlers.items():
                signal.signal(number, handler)
        print("Dashboard stopped. Its listening port is released.", flush=True)
    if not success:
        sys.exit(1)
