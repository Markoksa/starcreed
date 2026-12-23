FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STARCREED_DATA=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY starcreed ./starcreed
COPY fixtures ./fixtures
RUN useradd --create-home --uid 10001 starcreed && mkdir -p /data && chown -R starcreed /data /app
USER starcreed

EXPOSE 8000
VOLUME ["/data"]
CMD ["python", "-m", "starcreed", "run", "--host", "0.0.0.0", "--allow-remote", "--port", "8000"]
