# DEPRECATED: Use backend/Dockerfile.sandbox instead.
# This file is kept for backward compatibility only.
# Sandbox packages are now managed via the admin UI and built dynamically.
# See: tasks/sandbox-package-management-plan.md

FROM python:3.11-slim

# Node.js 20 LTS (via NodeSource)
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates && \
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y --no-install-recommends nodejs && \
    apt-get purge -y curl && \
    apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/*

# Python packages
RUN pip install --no-cache-dir \
    duckdb==1.2.1 \
    openpyxl==3.1.5 \
    pandas==2.2.3 \
    tabulate==0.9.0

# Working directories (created by sandbox adapter, but pre-create for clarity)
RUN mkdir -p /input /work /output

WORKDIR /work
