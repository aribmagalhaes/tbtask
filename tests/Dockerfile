FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap libseccomp2 tzdata \
    && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir numpy==2.3.5
WORKDIR /tests
COPY . /tests/
RUN mkdir -p /app /logs/verifier && chmod 755 /tests/test.sh
