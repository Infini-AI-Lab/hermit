#!/usr/bin/env bash
# Train, or evaluate, CaP-Agent0 on LIBERO-Pro: ../utils/launch.sh with this folder's configs (its header gives the
# commands and variables). Name the config: the paper's pipeline (paper.yaml) or ours (continual.yaml), e.g.
#   ASPIRE_ROOT=/path/to/ASPIRE ASPIRE_CONFIG=paper.yaml ./launch.sh
#   ASPIRE_ROOT=/path/to/ASPIRE ASPIRE_CONFIG=paper.yaml ./launch.sh eval --adapter final
: "${ASPIRE_CONFIG:?set ASPIRE_CONFIG: paper.yaml, continual.yaml, smoke_paper.yaml or smoke_continual.yaml}"
export ASPIRE_CONFIG
exec "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/../utils/launch.sh" cap_agent0 "$@"
