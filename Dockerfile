# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_PATH=/data/santa.db

WORKDIR /app

# Зависимости отдельным слоем — пересобираются только при изменении requirements.txt
COPY requirements.txt .
RUN pip install -r requirements.txt gunicorn==23.0.0

# Непривилегированный пользователь; /data — под SQLite (монтируется volume)
RUN useradd --system --uid 10001 --home-dir /app santa \
 && mkdir -p /data \
 && chown santa:santa /data

COPY --chown=santa:santa . .

USER santa
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# --preload: app.py (и init_db) импортируется один раз в мастер-процессе,
# поэтому воркеры не создают схему одновременно.
CMD ["gunicorn", "--preload", "--workers", "2", "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", "app:app"]
