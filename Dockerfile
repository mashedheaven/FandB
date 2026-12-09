# One image for every Python service (hub, clock, mocks, order-gen, staff-sim, runner).
FROM node:22-alpine AS app
WORKDIR /app
COPY employee-app/package.json employee-app/package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY employee-app/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY kitchen_core/ kitchen_core/
COPY hub/ hub/
COPY sim/ sim/
COPY sil/ sil/
COPY --from=app /app/dist employee-app/dist
EXPOSE 8000
CMD ["uvicorn", "hub.app:app", "--host", "0.0.0.0", "--port", "8000"]
