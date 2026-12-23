# One image for every service; docker-compose.yml chooses the start command.
ARG PYTHON_VERSION=3.12-slim

FROM python:${PYTHON_VERSION} AS builder
ENV POETRY_VERSION=2.5.3 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true
RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"
WORKDIR /app
COPY pyproject.toml poetry.lock ./
RUN poetry install --only main --no-root --no-ansi

# The embedding model is part of the image, so a running service never downloads anything.
# This stage does not use the lock file, so dependency changes do not download it again.
FROM python:${PYTHON_VERSION} AS model
RUN pip install --no-cache-dir "fastembed==0.10.0"
ENV FASTEMBED_CACHE_PATH=/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"

FROM builder AS test
RUN poetry install --no-root --no-ansi
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 \
    FASTEMBED_CACHE_PATH=/models HF_HUB_OFFLINE=1
COPY --from=model /models /models
COPY . .
CMD ["pytest", "-q"]

FROM python:${PYTHON_VERSION} AS runtime
RUN groupadd --gid 1000 app && useradd --uid 1000 --gid app --create-home app
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=model /models /models
COPY alembic.ini ./
COPY config ./config
COPY migrations ./migrations
COPY src ./src
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/models \
    HF_HUB_OFFLINE=1 \
    PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/live', timeout=4)"]
CMD ["uvicorn", "neural_gate.gateway.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
