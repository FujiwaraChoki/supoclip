# LongCut runs on SupoClip's backend image: same Python env, ffmpeg, fonts and src/ package.
# Build the backend first (docker compose build backend).
ARG BASE_IMAGE=supoclip-backend
FROM ${BASE_IMAGE}

# Demucs separates voice from music for --music remove (the default). It goes in without torchaudio, which
# LongCut never calls, so the torch the backend already has stays as is. The htdemucs model (about 80 MB) is
# downloaded here so renders work offline. Build with --build-arg LONGCUT_MUSIC_MODEL= to leave it all out;
# LongCut then only avoids music stretches.
ARG LONGCUT_MUSIC_MODEL=htdemucs
RUN if [ -n "$LONGCUT_MUSIC_MODEL" ]; then \
      uv pip install --python /app/.venv/bin/python --no-deps "demucs>=4.0.1" "openunmix>=1.2" && \
      uv pip install --python /app/.venv/bin/python dora-search einops julius lameenc pyyaml tqdm && \
      /app/.venv/bin/python -c "from demucs.pretrained import get_model; get_model('$LONGCUT_MUSIC_MODEL')"; \
    fi

COPY longcut/ /app/longcut/
COPY tests/ /app/longcut_tests/

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    LONGCUT_CACHE=/cache \
    LONGCUT_OUT=/out

ENTRYPOINT ["/app/.venv/bin/python", "-m", "longcut"]
CMD ["--help"]
