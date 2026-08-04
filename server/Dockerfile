FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN addgroup --system dosehearth && adduser --system --ingroup dosehearth dosehearth

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
# The compose profile targets PostgreSQL, so the driver ships in the image.
RUN python -m pip install --upgrade pip && python -m pip install ".[postgres]"

USER dosehearth
EXPOSE 8080
CMD ["uvicorn", "dosehearth.api:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
