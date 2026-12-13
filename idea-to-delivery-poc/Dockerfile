# Base image pinned by digest (python:3.13-slim). Refresh with:
#   Invoke-RestMethod https://registry.hub.docker.com/v2/repositories/library/python/tags/3.13-slim | % digest
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

# Override for networks that block PyPI, e.g. --build-arg PIP_INDEX_URL=https://packagefeedproxy.microsoft.io/pypi/simple/
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARTIFACTS_DIR=/tmp/idea2delivery/runs

WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes --index-url "${PIP_INDEX_URL}" -r requirements.lock

COPY app.py worker.py ./
COPY idea2delivery ./idea2delivery
COPY data ./data

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# One image, two Container Apps: the API (default command) and the durable worker (command: python worker.py).
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
