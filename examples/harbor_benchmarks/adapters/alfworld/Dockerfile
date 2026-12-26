FROM python:3.11-bookworm
# This benchmark only loads .tw-pddl files. Skip TextWorld's setup.sh, which
# downloads the unrelated Inform 7 compiler over HTTP and lacks Linux ARM64.
RUN curl -fsSL https://files.pythonhosted.org/packages/source/t/textworld/textworld-1.8.0.tar.gz -o /tmp/tw.tar.gz \
 && echo 'ea89ee9ac05c5e9e8167a847566dae39721d38533cbff6d1073e15b2a5d77ed0  /tmp/tw.tar.gz' | sha256sum -c - \
 && tar xzf /tmp/tw.tar.gz -C /tmp \
 && printf '#!/bin/sh\nexit 0\n' > /tmp/textworld-1.8.0/setup.sh
RUN --mount=type=cache,target=/root/.cache/pip pip install alfworld==0.4.2 '/tmp/textworld-1.8.0[pddl]' fast-downward-textworld==20.6.4
RUN useradd -m -s /bin/bash player && useradd --system --create-home episode \
 && install -d -o episode -m 755 /var/lib/episode && install -d -o player /app
COPY --chmod=0644 episode.py /opt/episode.py
COPY alf /usr/local/bin/alf
COPY --chown=episode --chmod=0400 game.tw-pddl /opt/game.tw-pddl
RUN chmod 755 /usr/local/bin/alf && echo '[]' > /var/lib/episode/actions.json
WORKDIR /app
ENV PYTHONHASHSEED=0
ENTRYPOINT ["/bin/sh", "-c", "runuser -u episode -- python /opt/episode.py serve & exec \"$@\"", "--"]
CMD ["sleep", "infinity"]
