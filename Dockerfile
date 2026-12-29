FROM node:22-alpine AS ui
WORKDIR /ui
COPY web/package.json ./
RUN npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.14-slim
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-services.txt && useradd -m router
COPY gateway/ gateway/
COPY web/index.html web/demo.html web/style.css web/
COPY --from=ui /ui/dist web/dist
USER router
EXPOSE 8000
CMD ["python","-m","uvicorn","gateway.main:app","--no-access-log","--host","0.0.0.0","--port","8000"]
