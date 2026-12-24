FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
COPY agent/requirements-person3.txt agent/
COPY adapters/requirements.txt adapters/
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/input /app/output

ENTRYPOINT ["python", "main.py"]
