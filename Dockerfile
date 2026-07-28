# Use an official Python slim runtime as a parent image
FROM python:3.11-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PORT=8080

# Set the working directory in the container
WORKDIR /app

# Install curl for health checking
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements file first for caching
COPY requirements.txt .

# Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code
COPY . .

# Expose default port
EXPOSE 10000

# Command to run migrations, seed 6 test shops, and start application
CMD ["sh", "-c", "alembic upgrade head && python -m scripts.seed_from_excel && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
