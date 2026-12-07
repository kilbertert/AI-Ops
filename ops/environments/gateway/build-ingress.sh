#!/usr/bin/env bash
# 固定合并修订生成单一环境回调片段；来源IP为私有部署参数，不入仓。
set -euo pipefail
umask 077
[[ $# -ge 4 ]] || { echo 'usage: build-ingress.sh MERGED_REV OUT.tar.gz GATEWAY SOURCE_IP...'; exit 2; }
revision=$(git rev-parse --verify "$1^{commit}")
git merge-base --is-ancestor "$revision" origin/main
out=$(realpath -m -- "$2")
gateway=$3
shift 3
[[ ! -e $out ]] || exit 2
work=$(mktemp -d)
trap 'find "$work" -depth -delete' EXIT
current=deploy/gateway-tool-ingress.conf.template
legacy=deploy/node-runtime/gateway-callback-locations.conf.template
renderer=tools/content/render_node_callback.py
if git cat-file -e "$revision:$current" 2>/dev/null; then
  git archive "$revision" "$renderer" "$current" ops/nginx/dify-consumer-callback.conf | tar -xf - -C "$work"
else
  # 回滚目标提供两份原始模板；投影器取自本次已合并的构建工具修订，不运行旧 Java 渲染流程。
  builder=$(git rev-parse --verify origin/main)
  printf 'compatibility renderer: %s\n' "$builder" >&2
  git archive "$builder" "$renderer" src/aiops_diagnostics/onboarding/host_release_agent.py | tar -xf - -C "$work"
  git archive "$revision" "$legacy" ops/nginx/dify-consumer-callback.conf | tar -xf - -C "$work"
  PYTHONPATH="$work/src/aiops_diagnostics/onboarding" python3 - "$work/$legacy" "$work/$current" <<'PYTHON'
from pathlib import Path
import sys
from host_release_agent import extract_relay_location
Path(sys.argv[2]).write_text(extract_relay_location(Path(sys.argv[1]).read_text()))
PYTHON
fi
mkdir "$work/bundle"
args=()
for source in "$@"; do args+=(--allow-source "$source"); done
python3 "$work/tools/content/render_node_callback.py" \
  --ingress --gateway "$gateway" "${args[@]}" --out "$work/bundle/aiops-tool-ingress.conf"
printf '%s\n' "$revision" > "$work/bundle/REVISION"
(cd "$work/bundle" && sha256sum REVISION aiops-tool-ingress.conf > SHA256SUMS)
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -czf "$out" -C "$work/bundle" .
sha256sum "$out"
