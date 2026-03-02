FROM python:3.11-slim
RUN pip install --no-cache-dir nanobot-ai==0.1.4.post3
WORKDIR /app
# Config directory mounted at runtime via volume
ENTRYPOINT ["nanobot", "run", "/app/config"]
