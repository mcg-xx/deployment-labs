"""Host-specific Docker troubleshooting for both local labs."""

import os
import platform


def docker_diagnostic(message):
    release = platform.release().lower()
    if os.environ.get("WSL_DISTRO_NAME") or "microsoft" in release or "wsl" in release:
        return (message + " For Docker Desktop, enable the WSL 2 engine, Linux containers, and "
                "Settings > Resources > WSL Integration for this distribution.")
    return message
