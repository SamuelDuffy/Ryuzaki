# Ryuzaki pipeline worker (ECS task: python -m textstyle_workers). No model stack: the
# worker still runs the sleeping mock scorer (docs/notes/W1-I.md), so no torch here.
#   docker buildx build --platform linux/arm64 -f docker/worker.Dockerfile -t ryuzaki-worker .
FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# The frozen lock needs every workspace member's pyproject to resolve.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/
COPY packages/eval/pyproject.toml packages/eval/
COPY packages/workers/pyproject.toml packages/workers/
COPY apps/api/pyproject.toml apps/api/
RUN uv sync --frozen --no-dev --package textstyle-workers --no-install-workspace
COPY packages/core packages/core
COPY packages/workers packages/workers
RUN uv sync --frozen --no-dev --package textstyle-workers
RUN useradd --create-home --uid 10001 textstyle
USER textstyle
ENV PATH=/app/.venv/bin:$PATH
CMD ["python", "-m", "textstyle_workers"]
