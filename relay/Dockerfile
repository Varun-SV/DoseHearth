FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN addgroup --system dosehearth-relay \
    && adduser --system --ingroup dosehearth-relay dosehearth-relay \
    && mkdir -p /var/lib/dosehearth-relay \
    && chown dosehearth-relay:dosehearth-relay /var/lib/dosehearth-relay

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN python -m pip install --upgrade pip && python -m pip install .

USER dosehearth-relay
EXPOSE 8090
CMD ["uvicorn", "dosehearth_relay.app:app", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]

