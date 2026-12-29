FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN python -m pip install --no-cache-dir uv==0.14.0 \
    && uv sync --locked --only-group api --no-cache \
    && uv pip check --python .venv/bin/python
ENV PATH="/app/.venv/bin:${PATH}"

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app app

# Model/vectorizer are bundled in the image; no runtime MLflow server required.
COPY src/mlops_zoomcamp/ /app/mlops_zoomcamp/
COPY module04/api.py /app/module04/api.py
COPY --chown=app:app module04/artifacts/ /app/module04/artifacts/

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3).read()" || exit 1

CMD ["python", "-m", "uvicorn", "module04.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
