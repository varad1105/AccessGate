FROM node:22-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS backend
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/tests ./tests
COPY backend/pytest.ini ./pytest.ini
COPY backend/data ./data
COPY backend/start.sh ./start.sh
RUN chmod +x ./start.sh
COPY --from=frontend-build /frontend/dist ./static
EXPOSE 8000
CMD ["./start.sh"]
