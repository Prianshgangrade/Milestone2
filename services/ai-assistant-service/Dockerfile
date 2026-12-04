FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVICE_NAME=ai-assistant-service
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Pre-download the tokenizer so chunking works without network at runtime.
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
COPY app ./app
# Prompts are NOT copied: compose mounts ./prompts at /app/prompts (PROMPTS_DIR=/app/prompts).
EXPOSE 8007
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8007", "--no-access-log"]
