FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY yonder/ ./yonder/
USER 10001:10001
ENTRYPOINT ["python", "-m", "yonder.server"]
CMD ["serve", "/data/guild", "--container"]
