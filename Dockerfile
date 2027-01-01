FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends unar par2 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    INFINITERRA_SECRET_FILE=/app/data/.infiniterra-secret \
    INFINITERRA_STAGING_DIR=/app/rar-tmp

COPY requirements.lock pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.lock
COPY app ./app
RUN pip install --no-cache-dir --no-deps . \
    && mkdir -p /app/data /app/rar-tmp && chown 1000:1000 /app/data /app/rar-tmp

USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--ws-max-size", "262144"]
