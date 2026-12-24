FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY sdk/ sdk/
COPY server/ server/
RUN pip install --no-cache-dir "./sdk[evals]" ./server
COPY --from=web /web/dist web/
ENV SPANBOOK_WEB=/app/web PYTHONUNBUFFERED=1
RUN useradd --create-home app
USER app
ENTRYPOINT ["spanbook-server"]
CMD ["api", "--host", "0.0.0.0"]
