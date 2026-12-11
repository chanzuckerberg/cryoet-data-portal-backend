# Slim image for the ingestion-PR SQS worker (Argus/EKS).
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY worker.py ./

# fixed non-root uid so the pod still starts if the cluster enforces runAsNonRoot
RUN useradd --create-home --uid 2999 worker
USER 2999

CMD ["python", "worker.py"]
