FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY redbot ./redbot
ENV DATABASE_PATH=/data/redbot.sqlite3 REDBOT_DOCKER=1
VOLUME /data
HEALTHCHECK --interval=60s --timeout=30s --start-period=120s --retries=3 CMD ["python", "-m", "redbot.health"]
CMD ["python", "-m", "redbot"]
