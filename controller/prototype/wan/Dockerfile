FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends wireguard-tools iproute2 openssl && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi==0.111.1 uvicorn==0.48.0 httpx==0.28.1 websockets==16.0
ENV PYTHONPATH=/src:/src/backend
WORKDIR /src
COPY src/ /src/
ENTRYPOINT ["/bin/sh","/src/controller/prototype/start.sh","relay"]
