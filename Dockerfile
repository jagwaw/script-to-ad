# Self-contained runner: the ops team only needs Docker.
#   docker build -t script-to-ad .
#   docker run --rm -v "$PWD/scripts:/app/scripts" -v "$PWD/out:/app/out" script-to-ad
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg flite \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENTRYPOINT ["python", "-m", "adpipe"]
CMD ["render", "scripts/", "--out", "out", "--workers", "2"]
