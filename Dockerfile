FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY data/india_places.json ./data/india_places.json
COPY data/india_states.geojson ./data/india_states.geojson
COPY data/court_to_state.json ./data/court_to_state.json
COPY data/seed_map.json ./data/seed_map.json
COPY data/seed_blacklist.json ./data/seed_blacklist.json
COPY data/sample_cases.jsonl ./data/sample_cases.jsonl

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
