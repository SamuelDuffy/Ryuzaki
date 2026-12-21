# Ryuzaki API, offline. Build: docker compose build   (see docs/OFFLINE.md)
FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# Dependencies first (cached layer), from the frozen lock, no dev tools.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/
COPY packages/eval/pyproject.toml packages/eval/
COPY packages/workers/pyproject.toml packages/workers/
COPY apps/api/pyproject.toml apps/api/
# CPU only: everything from the frozen lock EXCEPT torch and the GPU stack (4+ GB), then the
# CPU build of the SAME torch version. Keep TORCH_VERSION equal to uv.lock's torch.
ARG TORCH_VERSION=2.15.0
ARG GPU_PACKAGES="torch cuda-bindings cuda-pathfinder cuda-toolkit nvidia-cublas nvidia-cuda-cccl nvidia-cuda-cupti nvidia-cuda-nvrtc nvidia-cuda-runtime nvidia-cudnn-cu13 nvidia-cufft nvidia-cufile nvidia-cusolver nvidia-cusparse nvidia-cusparselt-cu13 nvidia-nccl-cu13 nvidia-nvjitlink nvidia-nvshmem-cu13 nvidia-nvtx triton"
ENV UV_NO_CACHE=1
RUN uv sync --frozen --no-dev --all-packages --all-extras --no-install-workspace \
      $(for p in $GPU_PACKAGES; do printf -- '--no-install-package %s ' "$p"; done) \
 && uv pip install --python .venv/bin/python --no-deps \
      --index-url https://download.pytorch.org/whl/cpu "torch==$TORCH_VERSION"
COPY packages packages
COPY apps/api apps/api
COPY scripts/verify_audit_log.py scripts/verify_audit_log.py
RUN uv sync --frozen --no-dev --all-packages --all-extras --inexact \
      $(for p in $GPU_PACKAGES; do printf -- '--no-install-package %s ' "$p"; done)
# Bake the pinned LUAR revision into the image; at runtime the hub is forced offline.
RUN uv run --no-sync python -c "from ryuzaki_core.encoders import LuarEncoder; e = LuarEncoder(); e._load(); print('LUAR', e.revision, e.dim)"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    RYUZAKI_PROFILE_BUNDLE=/app/data/models/profile.pkl \
    RYUZAKI_AUDIT_LOG=/audit/audit.jsonl \
    RYUZAKI_CASES_DIR=/cases
RUN useradd --create-home --uid 10001 ryuzaki && mkdir -p /audit /cases && chown ryuzaki /audit /cases
USER ryuzaki
EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "ryuzaki_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
