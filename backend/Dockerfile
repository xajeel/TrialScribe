FROM python:3.12.3-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.10.7 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin app

WORKDIR /app/backend

COPY . .

RUN uv sync --frozen --all-packages --no-dev \
    || uv sync --frozen --all-packages --no-dev \
    || uv sync --frozen --all-packages --no-dev \
    && chown -R app:app /app

USER app

ENV PATH="/app/backend/.venv/bin:$PATH"
