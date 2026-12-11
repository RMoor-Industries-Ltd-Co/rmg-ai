# GNUVERSE media ingestion worker (GNU-DES-001). Independent of the ALLEN image: no ffmpeg, no
# third-party packages — the service is stdlib-only. Build context is the repository root:
#   docker build -f gnu_ingest/Dockerfile -t gnu-ingest:0.1.0 .
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GNU_INGEST_STATE_DIR=/state
RUN useradd --system --uid 10001 --no-create-home ingest && mkdir /state && chown ingest /state
WORKDIR /app
COPY gnu_ingest ./gnu_ingest
USER ingest
VOLUME /state
CMD ["python", "-m", "gnu_ingest", "loop"]
