"""Where a number was measured."""

from __future__ import annotations

import os
import platform
import subprocess


def commit() -> str:
    if found := os.environ.get("GITHUB_SHA"):
        return found[:12]
    try:
        done = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, timeout=5)
        return done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def machine() -> str:
    where = "GitHub Actions, " if os.environ.get("GITHUB_ACTIONS") else ""
    return f"{where}{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs"
