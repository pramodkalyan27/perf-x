FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY ui ./ui

RUN pip install --no-cache-dir \
    streamlit>=1.39.0 \
    httpx>=0.27.2 \
    pyyaml>=6.0.2 \
    pandas>=2.2.0

EXPOSE 8501

CMD ["streamlit", "run", "ui/app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
