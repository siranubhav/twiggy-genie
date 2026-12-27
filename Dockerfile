# Step 1: build the web page. Node is not needed after this.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

# Step 2: the app itself.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/backend

# Packages first, so changing our code does not reinstall them.
COPY backend/requirements.txt backend/constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY backend/app app
COPY backend/scripts scripts
COPY backend/data data
COPY --from=web /web/dist /srv/frontend/dist

RUN useradd --no-create-home shop
USER shop

# The host chooses the port and passes it in PORT. Genie also uses it to reach our own /mcp.
CMD ["sh", "-c", "export PORT=${PORT:-8000}; exec uvicorn app.main:app --host 0.0.0.0 --port $PORT"]
