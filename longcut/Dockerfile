# LongCut runs on SupoClip's backend image: same Python env, ffmpeg, fonts and src/ package.
# Build the backend first (docker compose build backend).
ARG BASE_IMAGE=supoclip-backend
FROM ${BASE_IMAGE}

COPY longcut/ /app/longcut/
COPY tests/ /app/longcut_tests/

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    LONGCUT_CACHE=/cache \
    LONGCUT_OUT=/out

ENTRYPOINT ["/app/.venv/bin/python", "-m", "longcut"]
CMD ["--help"]
