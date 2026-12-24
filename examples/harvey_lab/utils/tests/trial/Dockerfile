FROM python:3.13-slim
WORKDIR /workspace
COPY documents/ documents/
RUN chmod -R a-w documents && mkdir output && chown 10001:10001 output
