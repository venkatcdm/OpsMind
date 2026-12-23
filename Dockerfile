FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Networks that inspect HTTPS: drop your company root CA (*.crt, PEM) into certs/
COPY certs/ /usr/local/share/ca-certificates/extra/
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
RUN update-ca-certificates

# OpenCV (used by the OCR engine) needs these shared libraries
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only torch keeps the image ~2 GB smaller than the default CUDA build
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu

COPY pyproject.toml README.md ./
COPY app ./app
COPY ingest ./ingest
COPY ops ./ops
COPY ui ./ui
COPY evals ./evals
COPY data ./data
RUN pip install .

RUN useradd --create-home --uid 10001 opsmind \
    && mkdir -p /home/opsmind/.cache \
    && chown -R opsmind /app /home/opsmind
USER opsmind

ENV OPSMIND_HOST=0.0.0.0 \
    OPSMIND_UI_HOST=0.0.0.0 \
    OPSMIND_SEED_RUNBOOKS_DIR=/app/data/seed_runbooks \
    HF_HOME=/home/opsmind/.cache/huggingface

EXPOSE 8000 7860

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]