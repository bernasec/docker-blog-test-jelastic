FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /data
VOLUME /data
EXPOSE 8080
# --preload: init do banco/secret roda 1x antes do fork dos workers (SQLite = poucos workers + threads)
CMD ["sh", "-c", "exec gunicorn --preload -w 2 --threads 4 -b 0.0.0.0:${PORT} --access-logfile - app:app"]
