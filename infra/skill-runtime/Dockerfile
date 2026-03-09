FROM python:3.11-slim

# Pre-installed tools for deep_agent sandbox
RUN pip install --no-cache-dir \
    duckdb==1.2.1 \
    openpyxl==3.1.5 \
    pandas==2.2.3

# Working directories (created by sandbox adapter, but pre-create for clarity)
RUN mkdir -p /input /work /output

WORKDIR /work
