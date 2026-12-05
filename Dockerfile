# Reproducible container: base image pinned to an exact tag, every Python
# dependency pinned (installed with --no-deps, then `pip check` fails the build
# if anything is missing or inconsistent).
FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-deps -r requirements-dev.txt && pip check

COPY . .
RUN python -m argus lint

# Default: end-to-end demo on generated sample data, then verify and replay
# the tamper-evident audit log.  Tests:  docker run --rm argus:1.0.0 python -m pytest
# Web app:  docker run --rm -p 8000:8000 argus:1.0.0 python -m argus serve --host 0.0.0.0
EXPOSE 8000
CMD ["sh", "-c", "python -m argus demo --calls 5000 --seed 7 --out out/demo && python -m argus verify-audit out/demo/audit.jsonl && python -m argus replay out/demo/sample_calls.jsonl --audit out/demo/audit.jsonl"]
