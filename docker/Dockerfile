# Image of the Python CLI `kubecost-auto-hpa` (src/kubecost_auto_hpa): validate-config, run, pilot-report.
# It is not the operator or the engine; those images are built from operator/ and engine/ by release.yml.
# Build from the repository root:
#   docker build -t kubecost-auto-hpa-cli:dev -f docker/Dockerfile .
#   docker run --rm kubecost-auto-hpa-cli:dev validate-config
# The package has no runtime dependencies, and `run` is a skeleton that makes no Kubernetes or cost API calls.

FROM python:3.12-slim AS builder
WORKDIR /build
# pyproject.toml reads README.md (readme) and the version from src/kubecost_auto_hpa/__init__.py.
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.12-slim AS runtime
RUN useradd --uid 65532 --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin cli
COPY --from=builder /install /usr/local
USER 65532:65532
# Dry-run is the package default; stated here so the image never depends on the caller's environment for it.
ENV DRY_RUN=true
ENTRYPOINT ["kubecost-auto-hpa"]
CMD ["--help"]
