FROM python:3.12.16-slim-trixie

# Pin a patched installer; pin a supported runtime toolchain.
RUN python -m pip install --no-cache-dir --upgrade pip==26.3.1

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*

# Install the heavy shared deps once
RUN pip install --no-cache-dir \
    "setuptools==84.1.0" "sqlalchemy==2.1.10" \
    mlflow==3.19.0 \
    scikit-learn==1.5.0 \
    xgboost==2.0.3 \
    pandas==2.2.2 \
    numpy==1.26.4 \
    psycopg2-binary==2.9.9 \
    boto3==1.34.131 \
    redis==5.0.4 \
    requests==2.33.0

WORKDIR /app
