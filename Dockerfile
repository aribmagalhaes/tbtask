FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir numpy==2.3.5
WORKDIR /app
COPY app/ /app/
RUN chmod 755 /app/offerplan/bin/offerplan
