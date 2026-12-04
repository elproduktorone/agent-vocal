FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    PIPER_DIR=/models/piper \
    WHISPER_DIR=/models/whisper

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Modèles de secours téléchargés pendant la construction (pas au premier appel).
ARG LOCAL_WHISPER_MODEL=small
ARG PIPER_VOICE=fr_FR-tom-medium
RUN mkdir -p /models/piper /models/whisper \
    && python -m piper.download_voices --download-dir /models/piper "${PIPER_VOICE}" \
    && python -c "from faster_whisper import WhisperModel; WhisperModel('${LOCAL_WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/models/whisper')"

COPY app ./app

# Utilisateur sans droits administrateur.
RUN useradd --create-home --uid 10001 agent \
    && chown -R agent:agent /models /app
USER agent

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
