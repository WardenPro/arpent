# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# One image for the three processes of the site; compose picks the command:
#   arpent-api (default)   the web site and its API, port 8003
#   arpent-mcp --http      the MCP server the assistant calls, port 8000
#   arpent-worker          the alerts of saved searches
# Built from the repository root: docker build -f deploy/Dockerfile .
# Base images are pinned by digest (Dependabot moves them): a tag can be
# re-pointed under us, a digest cannot.

# --- The SPA: Node only here, never in the final image (plan: no Node in prod).
FROM node:26-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS front
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=ca \
    if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; \
    npm ci --no-audit --no-fund
COPY frontend/ ./
# Vite writes into ../arpent/api/static, where the wheel picks it up.
RUN mkdir -p /src/arpent/api && npm run build

# --- The wheel, with the compiled SPA inside.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS wheel
WORKDIR /src
COPY pyproject.toml README.md ./
COPY arpent/ arpent/
COPY --from=front /src/arpent/api/static/ arpent/api/static/
RUN --mount=type=secret,id=ca \
    if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    pip wheel --no-cache-dir --no-deps -w /dist .

# --- Runtime.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
# The map's SQL needs DuckDB's h3 and sqlite extensions; they are fetched at
# build time so the containers run without outbound access. 0 only for a
# local build on a network that cannot reach extensions.duckdb.org.
ARG DUCKDB_EXTENSIONS=1
# The image's settings are ARPENT_DEFAULT_X, not ARPENT_X: an ARPENT_X or an
# LBC_X (env file from before the rename) given at run time always wins over
# them, even with the same value (arpent/paths.py).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARPENT_DEFAULT_CACHE_DB=/data/listings.db \
    DVF_DB_PATH=/data/dvf.duckdb \
    ARPENT_DEFAULT_APP_DB_URL=sqlite:////data/app.db \
    ARPENT_DEFAULT_DOCUMENTS_DIR=/data/documents \
    ARPENT_DEFAULT_IMAGE_CACHE=/data/cache/img \
    ARPENT_DEFAULT_API_HOST=0.0.0.0 \
    MCP_HTTP_HOST=0.0.0.0 \
    ARPENT_DEFAULT_LOG_FORMAT=json
# The release builds from a layer cache: a new value (release.yml passes the
# day) rebuilds from here on, so the upgrade below is at most a day old
# instead of frozen in the cache.
ARG APT_REFRESH=none
# Debian's security fixes land between two base images: the pinned digest
# would otherwise ship a fixed CVE until Dependabot's next bump (trivy
# gates the release on exactly that).
# --error-on=any: an unreachable mirror is a failed build, not a warning
# that quietly ships the old packages.
# postgresql-client: pg_dump for the worker's daily backup and pg_restore to
# put it back, when ARPENT_APP_DB_URL is Postgres (backup.py). Debian's client
# (17 on trixie) dumps any server up to its own version. Not pinned, like the
# upgrade above: the security fixes are the point, and a pin would break the
# build at Debian's next point release.
# hadolint ignore=DL3008
RUN apt-get update --error-on=any && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 arpent && mkdir /data && chown arpent:arpent /data
# Pinned dependencies first (a layer that changes rarely), then the app itself.
COPY deploy/requirements.lock /tmp/requirements.lock
# A network that intercepts TLS can pass its CA as a build secret
# (--secret id=ca,src=ca.pem); nothing of it stays in the image.
RUN --mount=type=secret,id=ca \
    if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    pip install --no-cache-dir --no-deps -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY --from=wheel /dist/ /tmp/dist/
# pip goes once the app is in: nothing runs it in the container, and it ships
# its own vendored msgpack, urllib3 and pkg_resources (setuptools), which trivy
# reports as fixable HIGH CVEs (pip 26.2.2, in the Python 3.13 base) that only a
# new pip release could clear. Without it, the image is what the app needs.
RUN pip install --no-cache-dir --no-deps /tmp/dist/*.whl && rm -rf /tmp/dist \
    && python -m pip uninstall --yes pip
# The reference builders `arpent-init` runs from the worker (arpent/bootstrap.py):
# standalone scripts, not part of the wheel.
COPY docker/dvf/build_*.py /opt/arpent/builders/
USER 10001
WORKDIR /home/arpent
# Readable by any uid, and named as the directory of installed extensions
# (duckdb_ext.py): a container run as another user (--user 1000 on a NAS
# whose data belongs to uid 1000) has its own empty $HOME: DuckDB loads the
# extension in place from here, instead of failing on h3.
RUN if [ "$DUCKDB_EXTENSIONS" = "1" ]; then \
      python -c "import duckdb; c = duckdb.connect(); c.sql('INSTALL h3 FROM community'); c.sql('INSTALL sqlite')" \
      && chmod -R a+rX /home/arpent/.duckdb && chmod 755 /home/arpent; \
    fi
# Keep the release tag even when the image is pulled as :latest.
ARG ARPENT_RELEASE=""
ENV ARPENT_DEFAULT_RELEASE=$ARPENT_RELEASE \
    ARPENT_DEFAULT_DUCKDB_EXTENSION_DIR=/home/arpent/.duckdb/extensions \
    ARPENT_DEFAULT_BUILDERS_DIR=/opt/arpent/builders
VOLUME ["/data"]
EXPOSE 8003 8000
# The site's probe; compose replaces it for the MCP server and the worker.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8003/healthz', timeout=4)"]
CMD ["arpent-api"]
