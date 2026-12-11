# AgenticGate-MoE gateway image (CONTRACT.md §4 + §8).
#
# Build context is the repository root:
#   docker build -f deploy/Dockerfile -t agenticgate/gateway:0.1.0 .
# The compose stack does this for you (deploy/compose/docker-compose.yml, build.context: ../..).
#
# Expected in the build context: pyproject.toml, README.md (referenced by pyproject),
# common/, eval_harness/, gateway/, host_exporter/ and configs/ (runtime config,
# contract §4.2). A missing path fails the COPY loudly - a half-built image that only
# breaks at runtime would be worse.
#
# Base image is pinned to a patch release; pin the digest in CI as well:
#   FROM python:3.12.16-slim-bookworm@sha256:<digest>   # add via docker buildx imagetools inspect

FROM python:3.12.16-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    AGX_RESULTS_DIR=/app/results

WORKDIR /app

# unprivileged runtime user; uid/gid 10001 matches the Helm securityContext
RUN groupadd --gid 10001 agx \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin agx

# hatchling resolves the readme named in pyproject.toml; keep the build green when
# only a partial tree (no README.md yet) is present
COPY pyproject.toml ./
RUN if [ ! -f README.md ]; then printf '# AgenticGate-MoE\n' > README.md; fi

COPY common ./common
COPY eval_harness ./eval_harness
COPY host_exporter ./host_exporter
COPY gateway ./gateway

RUN pip install --no-cache-dir "." \
 && python -c "import common, eval_harness, gateway, host_exporter" \
 && chown -R 10001:10001 /app

COPY configs ./configs

USER 10001:10001

EXPOSE 7070

# no curl/wget in slim: use the interpreter that is guaranteed to be there
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:7070/healthz', timeout=3).status == 200 else 1)"]

CMD ["python", "-m", "gateway", "--config", "/app/configs/gateway.yaml"]
