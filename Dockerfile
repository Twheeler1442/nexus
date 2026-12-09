FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY nexus ./nexus
RUN pip install --no-cache-dir ".[metrics]"
ENV NEXUS_HOME=/data NEXUS_SECRET_BACKEND=file
VOLUME /data
EXPOSE 7878
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7878/api/health')" || exit 1
# Listening on 0.0.0.0 inside the container: every API call still needs the token (docker compose exec nexus nexus token)
CMD ["python", "-m", "nexus", "serve", "--host", "0.0.0.0", "--port", "7878"]
