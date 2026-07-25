"""HEALTHCHECK for the container. Standard library only, no imports from main.py.

The HEALTHCHECK instruction is static in the image but the interval is a runtime
environment variable, so the comparison cannot be baked into the Dockerfile: this script
reads INTERVAL_MINUTES when it runs and compares it against the mtime of /tmp/last_success.

Exit 0 means healthy, exit 1 means unhealthy. A missing file is *not* unhealthy: only a
successfully completed iteration writes it, and with the default interval of six hours the
first one can legitimately take a while. Docker's start_period is what covers that window,
and after it the missing file does become unhealthy — which is the point, because
docker ps then shows unhealthy instead of a misleading up.
"""

from __future__ import annotations

import os
import sys
import time

LAST_SUCCESS_PATH = "/tmp/last_success"

#: How many intervals may go by without a successful iteration before the container is
#: considered unhealthy. Three leaves room for two transient failures in a row.
INTERVALS_ALLOWED = 3

DEFAULT_INTERVAL_MINUTES = 360


def interval_seconds() -> int:
    """INTERVAL_MINUTES as the loop sees it, falling back to the documented default.

    An unparseable value is not this script's problem to report: main.py already exits
    with code 4 on it, and a healthcheck that crashes says nothing useful.
    """
    raw = os.environ.get("INTERVAL_MINUTES", "").strip()
    try:
        minutes = int(raw)
    except ValueError:
        minutes = DEFAULT_INTERVAL_MINUTES
    if minutes < 1:
        minutes = DEFAULT_INTERVAL_MINUTES
    return minutes * 60


def is_healthy(now: float | None = None) -> bool:
    try:
        last_success = os.path.getmtime(LAST_SUCCESS_PATH)
    except OSError:
        # Still in the start_period, or the very first iteration has not finished yet.
        return False
    age = (now if now is not None else time.time()) - last_success
    return age < INTERVALS_ALLOWED * interval_seconds()


if __name__ == "__main__":
    sys.exit(0 if is_healthy() else 1)
