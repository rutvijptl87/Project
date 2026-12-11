#!/bin/sh
# Uploaded photos/files live on a persistent volume mounted at /data.
# On first start, copy the files that came with the code into it (never overwrites).
set -e
mkdir -p "${UPLOAD_DIR:-/data/uploads}"
if [ -d /app/backend/uploads ]; then
  cp -rn /app/backend/uploads/. "${UPLOAD_DIR:-/data/uploads}/" 2>/dev/null || true
fi
exec uvicorn server:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
