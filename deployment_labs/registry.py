"""Cache stable image tags separately for each product and filter compatible releases."""

import threading
import time

from .dashboard import now, safe_log, version_key


class ReleaseRegistry:
    """Product adapters supply registry names, repository rules and tag readers."""

    default_setup = "cluster"

    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def versions(self, features, refresh=False, setup=None):
        if setup is None:
            setup = self.default_setup
        features = self.selected_features(features, setup)
        required = {repo for version in self.release_tracks for repo in self.image_repositories(version, features)}
        with self.lock:
            pending = [repo for repo in required
                       if refresh or repo not in self.cache or time.monotonic() - self.cache[repo][1] > 900]
            errors = self._refresh(pending) if pending else []
            missing = required.difference(self.cache)
            versions = []
            if not missing:
                candidates = self.cache[self.primary_image][0]
                versions = sorted(
                    (version for version in candidates if self.compatible(version, features, setup)
                     and all(version in self.cache[repo][0] for repo in self.image_repositories(version, features))),
                    key=version_key, reverse=True,
                )
            result = {
                "versions": versions, "source": self.source, "stale": bool(errors),
                "updatedAt": min((self.cache[repo][2] for repo in required if repo in self.cache), default=None),
            }
            if errors:
                fallback = "No complete version catalog is available." if missing else "Showing cached versions."
                result["error"] = f"Could not refresh the {self.registry_name}. {fallback} " + "; ".join(errors)
            return result

    def _refresh(self, repositories):
        limit = threading.Semaphore(4)
        errors = []

        def fetch(repo):
            with limit:
                try:
                    self.cache[repo] = (self.fetch_tags(repo), time.monotonic(), now())
                except (OSError, ValueError, KeyError) as error:
                    errors.append(f"{repo}: {safe_log(str(error))}")

        # Registry requests must not keep Python alive after the HTTP server exits.
        workers = [threading.Thread(target=fetch, args=(repo,), daemon=True) for repo in repositories]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        return errors
