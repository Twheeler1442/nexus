FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY mnemo ./mnemo
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir ".[claude]"
ENV MNEMO_DATA=/data
VOLUME /data
EXPOSE 7860
# listening beyond localhost requires a token: docker run -p 7860:7860 -e MNEMO_TOKEN=... -v mnemo:/data mnemo
CMD ["python", "-m", "mnemo", "serve", "--host", "0.0.0.0", "--port", "7860"]
