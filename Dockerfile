FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SWARM_DOCKER=1 SWARM_DATA=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY . .

# Swarmer runs as an ordinary user, who can write only to /data.
RUN useradd --uid 1000 --no-create-home swarm && mkdir /data && chown swarm:swarm /data
USER swarm
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/setup', timeout=4)"]

CMD ["python", "manage.py", "run", "--port", "8080", "--no-browser"]
