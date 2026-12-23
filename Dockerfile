FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml ./
COPY nimbus ./nimbus
COPY contract ./contract
COPY dashboard ./dashboard
RUN pip install --no-cache-dir . && useradd --create-home nimbus && mkdir -p /data && chown nimbus /data
USER nimbus
ENV NIMBUS_DB=/data/nimbus.db
