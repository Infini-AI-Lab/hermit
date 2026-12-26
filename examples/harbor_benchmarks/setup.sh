#!/usr/bin/env bash
# Install under this project only. Uses this Hermit checkout and a pinned upstream Harbor checkout.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p .local
if command -v uv >/dev/null; then
  UV=$(command -v uv)
else
  UV="$PWD/.local/bin/uv"
  if [[ ! -x "$UV" ]]; then
    python3 -m pip install --target .local uv==0.13.16
  fi
fi
export UV_CACHE_DIR="$PWD/.local/uv-cache" UV_PYTHON_INSTALL_DIR="$PWD/.local/python" UV_PYTHON_BIN_DIR="$PWD/.local/bin"
export UV_SYSTEM_CERTS=true
checkout() {
  local dir=".local/$1" url="$2" rev="$3"
  if [[ ! -d "$dir/.git" ]]; then
    git clone --no-checkout --depth 1 --filter=blob:none "$url" "$dir"
    if [[ "$1" == harbor ]]; then
      git -C "$dir" sparse-checkout set adapters/{swebench_multilingual,livecodebench,osworld} src/harbor/{models,utils}
    fi
    git -C "$dir" fetch --depth 1 origin "$rev"
    git -C "$dir" checkout --detach "$rev"
  fi
  if [[ "$(git -C "$dir" rev-parse HEAD)" != "$rev" ]]; then
    echo "$dir exists with a different version. Expected $rev." >&2
    exit 1
  fi
}
checkout harbor https://github.com/harbor-framework/harbor.git 3fec2719c2e0e4270e55d771df5898557eeba9c0
for env in venv hermit-env upstream; do
  [[ -x .local/$env/bin/python ]] || "$UV" venv --python 3.13 ".local/$env"
done
"$UV" pip install --python .local/venv/bin/python 'harbor==0.25.0'
"$UV" pip install --python .local/upstream/bin/python 'harbor==0.25.0' 'datasets==3.6.0' 'swebench==4.1.0' toml
"$UV" pip install --python .local/hermit-env/bin/python -e ../.. Pillow
if [[ "${OSWORLD_CHECK:-0}" == 1 ]]; then
  "$UV" pip install --python .local/upstream/bin/python openpyxl rapidfuzz formulas lxml cssselect xmltodict tldextract
fi
