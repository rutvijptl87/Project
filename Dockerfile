# Creator Consultant office app: one container that builds the React frontend
# and runs the FastAPI backend, which also serves the built pages.
# Used by Railway (or any Docker host). Emergent ignores this file.

# ---- 1. Build the frontend ----
FROM node:20-slim AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
# Empty backend URL = call the API on the same address the page came from
ENV REACT_APP_BACKEND_URL="" CI=false GENERATE_SOURCEMAP=false
RUN npm run build

# ---- 2. Backend + built frontend ----
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FRONTEND_BUILD_DIR=/app/frontend_build \
    UPLOAD_DIR=/data/uploads
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=frontend /fe/build /app/frontend_build
COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh
EXPOSE 8000
CMD ["/app/start.sh"]
