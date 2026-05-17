FROM python:3.11-slim
RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    --trusted-host pypi.tuna.tsinghua.edu.cn \
    nanobot-ai==0.1.4.post3
WORKDIR /app
COPY entrypoint.sh /entrypoint.sh
COPY healthcheck.py /healthcheck.py
RUN chmod +x /entrypoint.sh
# Config directory mounted at runtime via volume
ENTRYPOINT ["/entrypoint.sh"]
