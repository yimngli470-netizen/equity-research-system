# Build with an empty context. No project files or credentials in the calculator.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
RUN python -m pip install --no-cache-dir --only-binary=:all: numpy==2.2.6 pandas==2.2.3 scipy==1.15.3
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HOME=/tmp
USER 65534:65534
WORKDIR /tmp
