FROM python:3.12-slim

# The token is passed in at runtime through the environment. It must never be baked
# into a layer, so there is no ARG/ENV for it here and no .env copied into the image.

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependencies first, so a change to main.py does not invalidate the pip layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py sync.py healthcheck.py ./

# Non-root. /tmp stays writable, which is all the lock file and the healthcheck
# timestamp need.
RUN useradd --create-home --shell /usr/sbin/nologin watchlist

# The state file lives here, on a named volume. The directory has to exist in the image
# and be owned by the app user *before* the volume is created: Docker copies the image
# directory's ownership onto a fresh named volume, and without this the mount lands
# root-owned and a non-root process cannot write state.json.
RUN mkdir -p /data && chown watchlist:watchlist /data
VOLUME ["/data"]

USER watchlist

# A script inside the image, not an inline expression: the HEALTHCHECK instruction is
# static but INTERVAL_MINUTES is a runtime variable, so the comparison has to be made when
# the check runs. Fails when the last successful iteration is older than
# 3 x INTERVAL_MINUTES, so docker ps shows unhealthy instead of a misleading up.
# start_period is set in the compose file, where the real interval is known.
HEALTHCHECK --interval=5m --timeout=10s --start-period=2m --retries=2 \
    CMD ["python", "/app/healthcheck.py"]

CMD ["python", "-u", "main.py"]
