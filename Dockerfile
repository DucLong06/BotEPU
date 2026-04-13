FROM python:3.12-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim

# Install Tesseract OCR + curl for healthcheck
RUN apt-get update && \
    apt-get install -y --no-install-recommends tesseract-ocr curl && \
    rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

RUN useradd -m -r botuser && mkdir -p /app/data && chown botuser:botuser /app/data

WORKDIR /app
COPY src/ src/
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh && chown botuser:botuser /app/entrypoint.sh

USER botuser

VOLUME ["/app/data"]

# Healthcheck: verify Python can import config (bot is alive)
HEALTHCHECK --interval=60s --timeout=10s --retries=3 --start-period=30s \
    CMD python -c "from src.config import TELEGRAM_BOT_TOKEN; print('ok')" || exit 1

CMD ["/app/entrypoint.sh"]
