FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY lid_bot ./lid_bot
COPY data ./data
RUN pip install --no-cache-dir .
ENV LID_DATA_DIR=/app/data DB_PATH=/data/lid_bot.sqlite3 PERSISTENCE_PATH=/data/lid_bot.pickle
VOLUME /data
CMD ["lid-bot"]
