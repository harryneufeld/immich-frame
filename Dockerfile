FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-dejavu-core fonts-inter fonts-ebgaramond fonts-dancingscript tzdata git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY immich_frame.py frame_theme.py frame_layouts.py ./
COPY assets/world_land.txt assets/

ENV DATA_DIR=/data PYTHONUNBUFFERED=1 TZ=Europe/Berlin
VOLUME /data
CMD ["python", "immich_frame.py"]
