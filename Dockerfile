# Image for the hosted public demo (Streamable HTTP). Local private use runs over stdio without Docker.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Only the files needed to install the package. .dockerignore also excludes .env and .git.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin repopilot \
    && mkdir -p /tmp/repopilot \
    && chown repopilot:repopilot /tmp/repopilot

USER repopilot

# Secrets (GITHUB_TOKEN) come only from the host's environment settings, never from the image.
# SQLite lives in /tmp: Render free instances have an ephemeral filesystem.
ENV REPOPILOT_TRANSPORT=http \
    DATABASE_PATH=/tmp/repopilot/audit.db \
    PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'), timeout=4)" || exit 1

CMD ["repopilot"]
