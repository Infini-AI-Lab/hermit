ARG BASE=python:3.13-slim
FROM ${BASE}
RUN useradd --create-home --uid 10001 lab \
 && mkdir -p /workspace/documents /workspace/output /workspace/work \
 && chown lab:lab /workspace/output /workspace/work
ENV HOME=/home/lab
WORKDIR /workspace/work
