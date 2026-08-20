# A single always-on container. Not serverless — the keyring dependency and the
# persistent scheduler both fight it, and there's no reason to.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts
COPY db ./db

RUN pip install --no-cache-dir ".[poller,gateway]"

# No system keyring in here; credentials come from the environment through the
# shim in zracing/keyring_env.py. Nothing is written to disk.
RUN useradd --create-home --uid 10001 zracing
USER zracing

CMD ["zracing"]
