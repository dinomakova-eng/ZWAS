FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --system --uid 10001 --create-home wtms && mkdir -p /app/state && chown wtms:wtms /app/state
COPY . .
USER wtms
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
