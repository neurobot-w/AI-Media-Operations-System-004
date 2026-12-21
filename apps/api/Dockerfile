FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    CHROMIUM_BIN=/usr/bin/chromium \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Media pipeline binaries for the video, audio, shorts and visual-QA stages:
# ffmpeg + ffprobe (the processors resolve them via PATH first), the drawtext
# and subtitles/libass filters, and DejaVu fonts at the exact path
# app/video/processing.py::_resolve_font checks, and tesseract for reading
# on-screen text in reference analysis, and Chromium, which draws the motion-graphic
# shots (app/visual/browser_scenes) headless. Installed before the pip
# layer so requirements.lock changes keep this layer cached.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core tesseract-ocr blender chromium \
    && rm -rf /var/lib/apt/lists/*

RUN addgroup --system app && adduser --system --ingroup app app
COPY requirements.lock /tmp/requirements.lock
RUN python -m pip install --upgrade pip && python -m pip install -r /tmp/requirements.lock

# Speech-recognition model for word timing, fetched once at build so the workers never
# depend on a download at run time (public weights, no key).
ENV WHISPER_MODEL_DIR=/opt/models/whisper
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8', download_root='/opt/models/whisper')" \
    && chmod -R a+rX /opt/models

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini

USER app
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
