FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    YONGIN_DATA_DIR=/app/data

WORKDIR /app

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

COPY --chown=appuser:appuser yongin_client.py alert_manager.py server.py ./
COPY --chown=appuser:appuser static ./static

USER appuser

EXPOSE 8080

CMD ["python3", "server.py", "--host", "0.0.0.0"]
