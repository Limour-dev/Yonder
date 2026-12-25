FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt && mkdir -m 700 /data && chown 10001:10001 /data
COPY *.py ./bridge/
USER 10001:10001
ENV BRIDGE_HOME=/data
ENTRYPOINT ["python", "-m", "bridge"]
CMD ["--help"]
