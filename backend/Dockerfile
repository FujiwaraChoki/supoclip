# Build from the repository root so the worker and browser use the same effects source.
# Fleece draws the animated graphics of dynamic edits (docs/dynamic-edits.md, "Animated graphics"). It adds about
# 660 MB including the CPU text detector, so it is only built with --build-arg FLEECE=on.
# The CLI and browser end up under /out. The Python worker installs the fleece extra below.
ARG FLEECE=off

FROM python:3.11.17-slim-trixie AS fleece-off
RUN mkdir -p /out

FROM node:22-trixie-slim AS fleece-on
# chrome-headless-shell from Chrome for Testing. Another version can draw text a pixel differently, so it is pinned.
ARG FLEECE_CHROME_VERSION=159.0.8154.112
ARG FLEECE_CHROME_SHA256=698e182d4e1144476a76e1453057a7cd8b4a5532270ff8813942df620b02a802
RUN [ "$(dpkg --print-architecture)" = amd64 ] || { echo "FLEECE=on needs linux/amd64" >&2; exit 1; }
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g pnpm@10.27.0 \
    && curl -fsSL -o /tmp/chrome.zip "https://storage.googleapis.com/chrome-for-testing-public/${FLEECE_CHROME_VERSION}/linux64/chrome-headless-shell-linux64.zip" \
    && echo "${FLEECE_CHROME_SHA256}  /tmp/chrome.zip" | sha256sum -c - \
    && unzip -q /tmp/chrome.zip -d /tmp/chrome && rm /tmp/chrome.zip \
    && mkdir -p /out/opt/fleece/bin /out/usr/local/bin \
    && mv /tmp/chrome/chrome-headless-shell-linux64 /out/opt/chrome-headless-shell
WORKDIR /fleece
COPY fleece/package.json fleece/pnpm-lock.yaml fleece/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY fleece/ ./
# onnxruntime-node brings its library for five systems; one is needed here.
RUN node scripts/build.ts --out /tmp/fleece \
    && rm -rf node_modules && pnpm install --prod --frozen-lockfile \
    && (cd node_modules/onnxruntime-node/bin/napi-v6 && rm -rf darwin win32 linux/arm64) \
    && cp -a /tmp/fleece/. /out/opt/fleece/ && mv node_modules /out/opt/fleece/ \
    && cp /usr/local/bin/node /out/opt/fleece/bin/node \
    && install -m 755 docker/fleece.sh /out/opt/fleece/bin/fleece \
    && ln -s /opt/fleece/bin/fleece /out/usr/local/bin/fleece
# DeepFilterNet (MIT/Apache-2.0) makes speech easier to follow over an engine or a street (src/media/clearer.py).
ARG DEEP_FILTER_VERSION=0.5.6
ARG DEEP_FILTER_SHA256=70775e251eee44c0f2451a1e833326cf8bcbbe304d3e7cd12851e6fce72ef7da
RUN curl -fsSL -o /out/usr/local/bin/deep-filter "https://github.com/Rikorose/DeepFilterNet/releases/download/v${DEEP_FILTER_VERSION}/deep-filter-${DEEP_FILTER_VERSION}-x86_64-unknown-linux-musl" \
    && echo "${DEEP_FILTER_SHA256}  /out/usr/local/bin/deep-filter" | sha256sum -c - \
    && chmod 755 /out/usr/local/bin/deep-filter

FROM fleece-${FLEECE} AS fleece

# Use Python 3.11 slim image
FROM python:3.11.17-slim-trixie

# Install system dependencies including ffmpeg and unzip (for deno).
# Noto provides fallback glyphs for multilingual captions (including Hindi)
# and colour emoji. libass/fontconfig selects them when a chosen font lacks glyphs.
RUN apt-get update && apt-get install -y \
    ffmpeg \
    tesseract-ocr \
    tesseract-ocr-eng \
    curl \
    unzip \
    fonts-noto-core \
    fonts-noto-cjk \
    fonts-noto-color-emoji \
    fontconfig \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

# Install deno, pinned: yt-dlp uses it for YouTube JS challenges, and the dynamic-edits renderer (src/fx_runtime)
# runs fx-core on @napi-rs/canvas under it. The npm cache is baked below so renders work offline.
ARG DENO_VERSION=2.9.8
RUN curl -fsSL https://deno.land/install.sh | sh -s v${DENO_VERSION}
ENV DENO_DIR=/root/.deno
ENV PATH="/root/.deno/bin:${PATH}"

# Install uv package manager
RUN pip install uv

# Set working directory
WORKDIR /app

# Copy pyproject.toml and uv.lock for dependency installation
COPY backend/pyproject.toml backend/uv.lock* ./

# New self-hosted setups can select CPU wheels without changing legacy builds.
ARG BACKEND_CPU_ONLY=false
ARG FLEECE
RUN uv venv .venv && \
    if [ "$BACKEND_CPU_ONLY" = "true" ]; then set -- --extra cpu; else set -- --extra cuda; fi && \
    if [ "$FLEECE" = "on" ]; then set -- "$@" --extra fleece; fi && \
    uv sync --frozen "$@"

# yt-dlp and its PO-token plugin are installed from uv.lock above.

# The small speech model that listens to the audio around each cut and corrects word times the transcript has
# wrong there (src/media/edge_listen.py). CLIP_EDGE_LISTEN=auto uses it only when the file is already on disk,
# so a render never waits on a download. About 460 MB; build with --build-arg EDGE_LISTEN_MODEL= to leave it out.
ARG EDGE_LISTEN_MODEL=small
RUN if [ -n "$EDGE_LISTEN_MODEL" ]; then \
      .venv/bin/python -c "import os, whisper; whisper._download(whisper._MODELS['$EDGE_LISTEN_MODEL'], os.path.join(os.path.expanduser('~'), '.cache', 'whisper'), False)"; \
    fi

# Bake the fx runtime's pinned npm/jsr cache into DENO_DIR before the source (layer cached on the lockfile).
# At runtime main.ts runs with --cached-only --frozen and never touches the network.
COPY backend/src/fx_runtime/deno.json backend/src/fx_runtime/deno.lock ./src/fx_runtime/
RUN cd src/fx_runtime && deno install --frozen

# Copy source code
COPY frontend/src/lib/fx/core/ /frontend/src/lib/fx/core/
COPY backend/src/ ./src/
COPY backend/LICENSE ./

# Fleece, when it was built (see the top). libnss3 is the one library of Chrome's this image does not have yet,
# and tini collects the processes Chrome leaves behind.
COPY --from=fleece /out/ /
RUN if [ -x /usr/local/bin/fleece ]; then \
      apt-get update && apt-get install -y --no-install-recommends libnss3 tini && rm -rf /var/lib/apt/lists/* \
      && fleece --version; \
    fi

# Copy fonts and transitions directories
COPY backend/fonts/ ./fonts/
COPY backend/transitions/ ./transitions/

# Self-hoster drop-in sounds and music beds for dynamic edits (FX_LIBRARY_DIR), like fonts/
COPY backend/fx_library/ ./fx_library/

# Create necessary directories for video processing
RUN mkdir -p /app/uploads /app/clips /app/logs /tmp

# Expose the port FastAPI will run on
EXPOSE 8000

# Activate virtual environment and start the application
CMD [".venv/bin/uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
