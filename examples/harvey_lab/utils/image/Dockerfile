FROM python:3.13-slim AS cli
COPY cache/*.tgz.verified /archives/
WORKDIR /archives
RUN echo '88c792e0d4dd8cdca9a2a31447e9bfb6b23bd90155685b4dc4a3ba5ac38792c0d4dcaf982cd05cef9f40dddc62cf9a9f200c6ca651257f396a31073e194eea9d  claude-code-linux-arm64-2.1.353.tgz.verified' | sha512sum -c - \
 && echo '2cbe624d08f20cbe18457e38116aa121f110e6e1a79a0c64401252c63652789f0bd4e83cde9765cd4256fcf449efaa1a570395821e875f0b8f12204d10753896  codex-0.164.0-linux-arm64.tgz.verified' | sha512sum -c - \
 && mkdir /opt/tools \
 && tar -xzf claude-code-linux-arm64-2.1.353.tgz.verified -C /opt/tools --strip-components=1 package/claude \
 && tar -xzf codex-0.164.0-linux-arm64.tgz.verified -C /opt/tools --strip-components=3

FROM python:3.13-slim
COPY --from=cli /opt/tools /opt/tools
ENV PATH="/opt/tools:/opt/tools/bin:/opt/tools/codex-path:${PATH}" \
    DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
RUN --mount=type=bind,source=cache,target=/wheels \
    pip install --no-index --find-links=/wheels python-docx==1.2.0 openpyxl==3.1.5 python-pptx==1.0.2 \
 && codex --version && claude --version
