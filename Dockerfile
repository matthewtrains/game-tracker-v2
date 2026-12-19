FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

# tzdata so the TZ environment variable works (dates of "today", monthly stats)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY gametracker ./gametracker
COPY CHANGELOG.md ./CHANGELOG.md

# Baked in by the GitHub Actions build; shown in the footer and used for the update check.
ARG APP_COMMIT=dev
ARG APP_BUILD_DATE=
ARG GITHUB_REPO=matthewtrains/game-tracker-v2
ENV APP_COMMIT=${APP_COMMIT} \
    APP_BUILD_DATE=${APP_BUILD_DATE} \
    GITHUB_REPO=${GITHUB_REPO}

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)" || exit 1

# --preload: the app (database migration, demo seeding) is set up once, before the workers fork.
CMD ["gunicorn", "--preload", "--workers", "2", "--threads", "4", "--timeout", "90", \
     "--bind", "0.0.0.0:8080", "gametracker:create_app()"]
