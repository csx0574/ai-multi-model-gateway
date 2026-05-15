FROM python:3.11-slim

WORKDIR /app

COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY gateway/ .

EXPOSE 3000

CMD ["uvicorn", "gateway:app", "--host", "0.0.0.0", "--port", "3000"]
