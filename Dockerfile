# One image serves all four compose services; they differ only by command.
# python:3.12-slim is multi-arch, so this builds on arm64 and amd64 without
# compiling anything: every pinned package ships prebuilt wheels for 3.12.
FROM python:3.12-slim

# PYTHONUNBUFFERED      - logs appear immediately, not when the buffer flushes,
#                         so `docker compose run` shows progress in real time.
# PYTHONDONTWRITEBYTECODE - no .pyc clutter in the mounted source tree.
# PYTHONPATH            - lets app/ and tests/ import the pipeline package.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/work

WORKDIR /work

# Dependencies first, in their own layer: editing source below does not
# invalidate the pip cache, so rebuilds during development stay fast.
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip==24.3.1 \
 && pip install --no-cache-dir -r requirements.txt

# Source is baked into the image rather than mounted, so `docker compose build`
# genuinely proves the image is self-contained. Only data/, outputs/ and logs/
# are mounted at run time (see docker-compose.yml).
COPY config/ ./config/
COPY pipeline/ ./pipeline/
COPY app/ ./app/
COPY tests/ ./tests/
COPY sql/ ./sql/
COPY exploration/ ./exploration/

# Overridden by every service in docker-compose.yml; present so that a bare
# `docker run` on this image does something sensible rather than nothing.
CMD ["python", "-m", "pipeline.run"]
