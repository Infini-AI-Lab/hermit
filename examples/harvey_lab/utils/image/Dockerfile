# build.py stages only the target architecture's verified CLI archives and wheels.
FROM python:3.13-slim AS cli
RUN --mount=type=bind,target=/archives \
    mkdir /opt/tools \
 && tar -xzf /archives/claude-code-linux-*.tgz.verified -C /opt/tools --strip-components=1 package/claude \
 && tar -xzf /archives/codex-*.tgz.verified -C /opt/tools --strip-components=3

FROM python:3.13-slim
COPY --from=cli /opt/tools /opt/tools
ENV PATH="/opt/tools:/opt/tools/bin:/opt/tools/codex-path:${PATH}" \
    DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
RUN --mount=type=bind,target=/wheels \
    pip install --no-index --find-links=/wheels python-docx==1.2.0 openpyxl==3.1.5 python-pptx==1.0.2 \
 && codex --version && claude --version
