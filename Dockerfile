# Stage 1: Build official orzogc/fake115uploader static binary for target architecture
FROM --platform=$BUILDPLATFORM golang:1.22-alpine AS uploader-builder

ARG TARGETOS=linux
ARG TARGETARCH=amd64

RUN apk add --no-cache git ca-certificates
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} \
    go install -ldflags="-s -w" github.com/orzogc/fake115uploader@latest && \
    cp /go/bin/${TARGETOS}_${TARGETARCH}/fake115uploader /fake115uploader 2>/dev/null || \
    cp /go/bin/fake115uploader /fake115uploader

# Stage 2: Lightweight Python runtime for Web Panel + Task Queue
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    DATA_DIR=/data \
    MEDIA_ROOT=/media \
    HOST=0.0.0.0 \
    PORT=8115 \
    FAKE115_BIN=/usr/local/bin/fake115uploader

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata && \
    rm -rf /var/lib/apt/lists/*

COPY --from=uploader-builder /fake115uploader /usr/local/bin/fake115uploader
RUN chmod +x /usr/local/bin/fake115uploader

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY web ./web

RUN mkdir -p /data /media

EXPOSE 8115

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8115/api/system/info', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8115"]
