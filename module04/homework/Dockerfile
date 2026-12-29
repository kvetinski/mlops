
FROM agrigorev/zoomcamp-model:mlops-2024-3.10.13-slim

WORKDIR /app

RUN python -m pip install --no-cache-dir \
    numpy==1.26.4 \
    scikit-learn==1.5.0 \
    pandas==2.2.3 \
    pyarrow==17.0.0

# Use the repository root as build context with Dockerfile.dockerignore.
COPY src/mlops_zoomcamp/__init__.py src/mlops_zoomcamp/trips.py src/mlops_zoomcamp/yellow_batch.py /app/mlops_zoomcamp/
COPY module04/homework/score.py /app/score.py

ENTRYPOINT ["python", "/app/score.py"]
