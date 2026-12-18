FROM astral/uv:0.11 AS uv

FROM python:3.14-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM python:3.14-slim
RUN useradd --system --uid 10001 --no-create-home switchyard
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY config/ config/
COPY migrations/ migrations/
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
USER switchyard
EXPOSE 8700 8701
CMD ["switchyard"]
