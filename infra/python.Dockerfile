FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=0 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 aero && useradd -m -u 10001 -g 10001 aero \
    && mkdir -p /data /runtime /viewer /provisioning \
    && chown 10001:10001 /data /runtime /viewer
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python
COPY src src
COPY README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --python /usr/local/bin/python
COPY infra/entrypoint.sh infra/entrypoint.sh
COPY infra/dagster/dagster.yaml infra/dagster/dagster.yaml
COPY scripts scripts
WORKDIR /data
USER 10001:10001
ENTRYPOINT ["/app/infra/entrypoint.sh"]
CMD ["api"]
