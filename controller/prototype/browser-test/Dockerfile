FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends chromium chromium-driver python3-selenium libnss3-tools ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m tester && mkdir -p /etc/chromium/policies/managed
COPY select-client.json /etc/chromium/policies/managed/
COPY check.py /check.py
USER tester
ENTRYPOINT ["python3", "/check.py"]
