FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    MOCK_STATUS=200 \
    TELEBIRR_ENCRYPTION_KEY=telebirr-secret-encryption-key-2026!

RUN pip install --no-cache-dir cryptography>=42.0.0

RUN groupadd --system appuser \
    && useradd --system --gid appuser --create-home appuser

WORKDIR /app

COPY --chown=appuser:appuser mock_server.py .

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=3)"]

CMD ["sh", "-c", "exec python mock_server.py --port \"${PORT}\" --status \"${MOCK_STATUS}\" --key \"${TELEBIRR_ENCRYPTION_KEY}\""]
