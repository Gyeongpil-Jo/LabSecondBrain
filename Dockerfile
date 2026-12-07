# syntax=docker/dockerfile:1
# Lab Second Brain Web: one image with the FastAPI backend, the built SPA, the
# pinned Node CLIs, LibreOffice + poppler for slide rendering and git (docs 07 4.1).
#
#   docker compose build                 -> target runtime (docker-compose.yml)
#   docker compose -f docker-compose.yml -f docker-compose.dev.yml build -> target dev

ARG PYTHON_IMAGE=python:3.11-slim-trixie
ARG NODE_IMAGE=node:24-trixie-slim

# ---------- frontend: static build, runs on the build machine's architecture ----------
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- nodetools: knap, defuddle, linkedom for the target architecture ----------
# --omit=optional is not passed: defuddle declares linkedom as an optional dependency.
FROM ${NODE_IMAGE} AS nodetools
WORKDIR /src/node_tools
COPY backend/node_tools/package.json backend/node_tools/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund

# ---------- pydeps: pinned runtime requirements in a venv ----------
FROM ${PYTHON_IMAGE} AS pydeps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
COPY backend/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --no-deps -r /tmp/requirements.txt

# ---------- runtime: the image docker-compose.yml runs ----------
FROM ${PYTHON_IMAGE} AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
      git tini tzdata libreoffice-impress-nogui poppler-utils fontconfig \
      fonts-noto-cjk fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
 && rm -rf /var/lib/apt/lists/* && fc-cache -f \
 && git config --system --add safe.directory /data/vault \
 && groupadd -g 1000 labsb && useradd -u 1000 -g 1000 -M -d /data/state/home labsb \
 && mkdir -p /data/vault /data/raw /data/ppt_watch /data/user_profiles /data/state \
 && chmod 1777 /data/state
ENV VAULT_PATH=/data/vault RAW_DATA_PATH=/data/raw PPT_WATCH_PATH=/data/ppt_watch \
    USER_PROFILES_PATH=/data/user_profiles STATE_PATH=/data/state HOME=/data/state/home \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=nodetools /usr/local/bin/node /usr/local/bin/node
COPY --from=pydeps /opt/venv /opt/venv
WORKDIR /app
COPY backend/ ./backend/
COPY --from=nodetools /src/node_tools/node_modules ./backend/node_tools/node_modules
COPY profiles/ ./profiles/
COPY config/ ./config/
COPY sample_vault/ ./sample_vault/
COPY sample_vault_md/ ./sample_vault_md/
COPY --from=frontend /src/frontend/dist ./frontend/dist
# The default user; compose replaces it with PUID:PGID. Any uid works: /app is
# world-readable and /data/state is mode 1777.
USER 1000:1000
EXPOSE 8080
# --start-interval (Docker Engine 25+) probes every second during the start period,
# so `docker compose up --wait` returns once /api/health answers instead of after
# the first 30 s interval. Older engines ignore it and probe every 30 s.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=1s --retries=3 CMD ["python", "-c", \
  "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"]
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8080"]

# ---------- dev: runtime + test and lint tools (docker-compose.dev.yml, CI) ----------
# The sample folders and env.example are not in the image (.dockerignore); tests
# that read them get them mounted read-only from the repository (docs 07 4.1).
# Both sets are mounted: the md test modules import sample_ppt_watch_md and the
# md first-tick test renders its deck from sample_raw_data_md/sample_ppt_watch_md:
#   docker run --rm --network none \
#     -v "$PWD/sample_raw_data:/app/sample_raw_data:ro" \
#     -v "$PWD/sample_ppt_watch:/app/sample_ppt_watch:ro" \
#     -v "$PWD/sample_raw_data_md:/app/sample_raw_data_md:ro" \
#     -v "$PWD/sample_ppt_watch_md:/app/sample_ppt_watch_md:ro" \
#     -v "$PWD/env.example:/app/env.example:ro" \
#     lab-second-brain-web:dev pytest backend/tests -m requires_soffice -p no:cacheprovider -rs
FROM runtime AS dev
USER root
COPY backend/requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --no-cache-dir --no-deps -r /tmp/requirements-dev.txt \
 && rm /tmp/requirements-dev.txt
# pytest reads its markers, testpaths and pythonpath from pyproject.toml.
COPY pyproject.toml ./
ENV LSB_REQUIRE_SOFFICE=1
USER 1000:1000
