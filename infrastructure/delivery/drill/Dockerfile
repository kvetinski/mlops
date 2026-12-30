# A deliberately broken candidate. Keep fault injection outside the real API image.
ARG BASE
FROM ${BASE}
COPY --chown=app:app broken.py /app/broken.py
CMD ["python", "-m", "uvicorn", "broken:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
