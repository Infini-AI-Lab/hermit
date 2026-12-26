ARG BASE=python:3.13-slim
FROM ${BASE}
RUN --mount=type=bind,target=/build \
    tar -xzf /build/pandoc.verified --strip-components=2 -C /usr/local/bin --wildcards '*/bin/pandoc' \
 && pandoc --version | head -1

RUN --mount=type=bind,target=/build \
    python -m venv /opt/lab \
 && /opt/lab/bin/pip install --no-cache-dir --no-index --find-links=/build lab-core==1.4.0 \
 && /opt/lab/bin/pip check \
 && /opt/lab/bin/python -c "from lab_core.evaluation import run_eval, scoring; assert '3.11' in scoring.pandoc_version()"
