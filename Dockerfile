FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY src/hasteModeration/requirements.txt .
RUN pip install -r requirements.txt

COPY src/hasteModeration/moderateMain.py .

# Secrets (DISCORD_TOKEN, OPENROUTER_API_KEY, MOD_CHANNEL_ID) come from `fly secrets set`.
CMD ["python", "moderateMain.py"]
