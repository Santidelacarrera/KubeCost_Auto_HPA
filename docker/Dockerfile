# Multi-stage build for kubecost-auto-hpa engine
# Build: docker build -t kubecost-auto-hpa-engine:latest -f docker/Dockerfile .

# Build stage
FROM python:3.12-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# Copy source first for better layer caching
COPY pyproject.toml ./
COPY src/ ./src/

# Install with cache
RUN pip install --no-cache-dir -e ".[runtime]" --target=/install

# Runtime stage
FROM python:3.12-slim AS runtime

# Create non-root user
RUN useradd -u 65532 -r -m -d /app appuser

WORKDIR /app

# Copy installed packages from builder
COPY --from=builder /install /usr/local/lib/python3.12/site-packages
COPY --from=builder /install /usr/local/bin

# Copy application
COPY src/kubecost_auto_hpa ./src/kubecost_auto_hpa

# Create data and log directories
RUN mkdir -p /data /logs && chown -R appuser:appuser /app /data /logs

# Switch to non-root user
USER appuser

# Environment
ENV PORT=8000
ENV DRY_RUN=true

EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/healthz')" || exit 1

# Default command (observe-only mode)
CMD ["python", "-m", "kubecost_auto_hpa.server"]