# Official multi-arch image (amd64 + arm64); psycopg-binary ships wheels for both.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY simulator ./simulator
COPY tests ./tests
COPY pytest.ini .

RUN useradd --create-home --uid 10001 pigeon
USER pigeon

EXPOSE 8000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
