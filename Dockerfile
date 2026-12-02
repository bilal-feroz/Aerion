# Aerion: the dashboard, the agents and the trained failure model in one image.
#   docker compose up --build        then open http://localhost:8787
FROM python:3.11-slim

# The app listens on PORT when a hosting platform sets it, and on 8787 otherwise.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AERION_HOST=0.0.0.0 \
    AERION_DATA_DIR=/data

# LightGBM needs the OpenMP runtime, which the slim image does not include.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-app.txt .
RUN pip install -r requirements-app.txt

# The app with the trained model and its fitted preprocessing (aerion/artifacts) and the code that defines the
# model classes (aerion/ml). Nothing is trained when the image is built or started.
COPY aerion ./aerion

# Run as an ordinary user. /data holds the activity log, proposals and uploaded files.
RUN useradd --create-home --uid 1000 aerion && mkdir -p /data && chown aerion /data
USER aerion
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % (os.environ.get('AERION_PORT') or os.environ.get('PORT') or 8787), timeout=3)"

CMD ["python", "-m", "aerion"]
