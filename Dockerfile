FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY deploy ./deploy
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"
ENV TVHUB_MODEL_DIR=/app/models
RUN python -c "from tvhub.reco.embed import FastEmbedder; FastEmbedder()"
CMD ["tvhub", "--config", "/app/deploy/cloud.config.toml", "serve"]
