# Runs the whole pipeline in a container, so it works the same on any machine.
#
#   docker build -t pula-yield-pipeline .
#   docker run --rm -v "$PWD/data:/app/data" -v "$PWD/reports:/app/reports" \
#       -v "$PWD/outputs:/app/outputs" pula-yield-pipeline
#
# The volumes keep the downloaded files, the database and the outputs on the host
# between runs. Without them everything is rebuilt inside the container and lost
# when it stops.

# The base image can be swapped at build time. CI pulls the same official image
# from the AWS mirror, because Docker Hub rate-limits GitHub's shared runners.
ARG BASE_IMAGE=python:3.14-slim
FROM ${BASE_IMAGE}

# No .pyc files, and log lines appear straight away.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so this layer is reused when only the code changes.
# All of them, including GeoPandas and pyogrio, install from pre-built wheels.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY sql/ sql/
COPY tests/ tests/
COPY pytest.ini .
COPY data/district_aliases.csv data/district_aliases.csv

# Run as a normal user rather than root.
RUN useradd --create-home pipeline && chown -R pipeline /app
USER pipeline

# The one command: fetch -> load raw -> build and check -> report -> geospatial.
CMD ["python", "src/pipeline.py"]
