FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt requirements.docker.lock ./
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.docker.lock -r requirements.txt
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY yonder/ ./yonder/
COPY skills/yonder/scripts/ ./skills/yonder/scripts/
USER 10001:10001
ENTRYPOINT ["python", "-m", "yonder.server"]
CMD ["serve", "/data/guild", "--container"]
