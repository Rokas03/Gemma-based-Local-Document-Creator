FROM python:3.11-slim

WORKDIR /app

# No heavy C++ build tools required since we moved to pure Python vector math
RUN apt-get update && apt-get install -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run uvicorn bound to all interfaces inside the container, but docker-compose limits it externally
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
