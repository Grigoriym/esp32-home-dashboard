FROM python:3.13-slim
# Europe/Berlin for the warnings' "today" (zoneinfo falls back to this package).
RUN pip install --no-cache-dir tzdata
WORKDIR /app
COPY feed.py .
ENV PYTHONUNBUFFERED=1
CMD ["python", "feed.py"]
