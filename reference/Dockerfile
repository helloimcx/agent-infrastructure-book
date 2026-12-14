FROM python:3.12-slim
WORKDIR /app
COPY reference/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && useradd -m -u 10001 agent
COPY examples /app/examples
COPY reference /app/reference
ENV PYTHONPATH=/app/examples:/app/reference PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["python", "/app/reference/service.py"]
