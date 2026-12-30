FROM python:3.12.16-slim-trixie

# Pin a patched installer; pin a supported runtime toolchain.
RUN python -m pip install --no-cache-dir --upgrade pip==26.3.1
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "setuptools==84.1.0" "sqlalchemy==2.1.10" mlflow==3.19.0 psycopg2-binary boto3
EXPOSE 5000
CMD ["mlflow", "server", \
     "--backend-store-uri", "postgresql+psycopg2://mlops:mlops@postgres:5432/mlops", \
     "--default-artifact-root", "/mlflow/artifacts", \
     "--allowed-hosts", "mlflow:5000,localhost:5000,127.0.0.1:5000", \
     "--host", "0.0.0.0", \
     "--port", "5000"]
