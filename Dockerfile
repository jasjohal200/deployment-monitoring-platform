# syntax=docker/dockerfile:1
FROM python:3.12-slim

# Fail fast, no .pyc clutter, unbuffered logs for `docker logs`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# No third-party dependencies: the app is standard library only,
# so there is nothing to pip install and the image stays small.
COPY app/ ./app/
COPY scripts/health_check.py ./scripts/health_check.py

# Run as a non-root user.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Liveness/readiness probe using the same script CI and rollback use.
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python3", "scripts/health_check.py", "--url", "http://localhost:8000/health", "--retries", "1", "--timeout", "2"]

CMD ["python3", "-m", "app.server"]
