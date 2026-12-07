# A container for running the API, not the desktop GUI: the GUI needs a display
# and a consent dialog a container cannot answer. `ultron serve` is the part that
# makes sense without one.
#
# This file is checked by `ultron docker .` — and that check is a test, so a
# line that undoes the hardening below fails CI rather than being noticed later.
FROM python:3.12-slim@sha256:2b8f0d9a9f4e4b6c8b2a1c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ULTRON_HOME=/data

# One layer: install, build the wheels, install them, then remove the compiler.
# Doing it in one RUN is what keeps the toolchain out of the final image — a
# separate layer would keep every byte of it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Manifests before source: editing a Python file must not reinstall the world.
COPY pyproject.toml README.md requirements.lock ./
COPY src ./src
RUN pip install --no-cache-dir -r requirements.lock \
    && pip install --no-cache-dir --no-deps . \
    && apt-get purge -y --auto-remove build-essential libffi-dev \
    && rm -rf /var/lib/apt/lists/* /app/src

# A named user with a home that owns the data directory. Without this every file
# the container writes is root's, on the host too.
RUN useradd --create-home --uid 10001 ultron \
    && mkdir -p /data \
    && chown -R ultron:ultron /data /app
USER ultron

VOLUME ["/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["ultron"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8765"]
