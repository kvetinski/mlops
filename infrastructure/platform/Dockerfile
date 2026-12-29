FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1 \
    AWS_EC2_METADATA_DISABLED=true OPENBLAS_NUM_THREADS=1
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN python -m pip install --no-cache-dir uv==0.14.0 \
    && uv sync --locked --only-group platform --no-cache \
    && uv pip check --python .venv/bin/python \
    && useradd --uid 10001 --create-home tracker
ENV PATH="/srv/.venv/bin:${PATH}"
USER tracker
WORKDIR /home/tracker
ENTRYPOINT ["mlflow","server"]
