FROM mlops-base
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=experiment_support /evaluation.py /app/experiments/evaluation.py
CMD ["uvicorn", "retrain_service:app", "--host", "0.0.0.0", "--port", "8001"]
