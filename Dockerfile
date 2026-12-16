FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    INCIDENT_DB=/state/store/incidents.sqlite3 \
    DIAGNOSTIC_MODEL=/app/models/diagnostic.joblib \
    DIAGNOSTIC_CASES=/app/data/sample/rcaeval \
    LAB_HOST=0.0.0.0 LAB_PORT=8100
WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt \
    && useradd --uid 10001 --user-group --no-create-home incident \
    && install -d -o incident -g incident /state/store

# Le modèle entraîné et les incidents de démonstration changent moins souvent que le code.
COPY models/diagnostic.joblib ./models/
COPY data/sample/rcaeval ./data/sample/rcaeval
COPY metrics/test.json metrics/remediation.json ./metrics/
COPY incident_api.py incident_engine.py incident_lab.py incident_monitor.py incident_ml.py diagnostic_api.py remediation.py ./
COPY web ./web

USER incident
EXPOSE 8000 8100
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "incident_api:app", "--host", "0.0.0.0", "--port", "8000"]
