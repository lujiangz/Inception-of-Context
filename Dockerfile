FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ANONYMIZED_TELEMETRY=False
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# kaynak imaja da girer (tek başına `docker run` çalışsın); compose ayrıca bind-mount eder
COPY . .
# container içinde tüm arayüzlerde dinler; dışarı yalnız compose'daki 127.0.0.1 eşlemesiyle açılır
CMD ["python", "p2/server.py", "demo", "--host", "0.0.0.0", "--port", "8050"]
