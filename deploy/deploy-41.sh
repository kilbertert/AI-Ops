#!/usr/bin/env bash
#
# deploy-41.sh — 把本仓 src/ 或不可变 OCI 镜像部署到 41（AI-Ops Gateway 生产环境）。
#
# USAGE:
#   deploy/deploy-41.sh --commit <sha> [--force-drain] [--oci-image <repo>@sha256:<64hex>] [--dry-run]
#   deploy/deploy-41.sh --rollback-to <sha> [--oci-image <repo>@sha256:<64hex>] [--dry-run]
#
#   --commit <sha>       部署该 commit 的 src/（由 cd.yml 传显式选定的完整 SHA）
#   --rollback-to <sha>  用同一套流程重部署一个已知良好的 commit（应急回滚默认跳过在飞排空）
#   --force-drain        显式跳过重启前的在飞任务排空等待（亦可用 FORCE_DRAIN=1）
#   --oci-image <ref>    受控 OCI 容器镜像切换模式（须为 <registry>/<repo>@sha256:<64hex>，
#                        仅与 --commit / --rollback-to 配合使用，不上传 src/ tarball）
#   --dry-run            打包（或校验 OCI 引用）并打印将要执行的远端命令；**不碰 41**
#
# 环境变量：
#   FORCE_DRAIN=1        等价于 --force-drain
#   DRAIN_TIMEOUT_SEC    在飞任务排空轮询上限秒数（默认 45）
#
# Why this script exists: the deploy was runbook prose (§2 of
# docs/agents/env-41-runbook.md) executed by hand. It is now a script so that
# the automated path and the manual path cannot drift apart — the drift that
# §2's tar/rsync pairing bug came from (see docs/validation.md 2026-09-23).
#
# Two things it deliberately does NOT do:
#   * business acceptance — that needs a thirdSession issued by the business
#     side; §5/§6 forbid CI from self-certifying it. This proves technical
#     health only.
#   * invent its own host transport — it drives `dev-host`, which already
#     enforces the policy gate (identity assertion + --artifact-sha256).
#     A hand-rolled ssh+rsync here would bypass "changes reach a service host
#     only as an identified artifact".
set -euo pipefail

PROG=${0##*/}
HOST_TARGET=41
REMOTE_SRC=/opt/aiops-41/src
SERVICE=aiops-gateway-41.service
# 服务在 41 上的绑定地址（2026-09-30 D-2 起由 loopback 改为**容器网桥**，
# 因为公司网关要从那条网桥到达 AI-Ops，见 runbook 的 D-2 与 fleet 记录的暴露决定）。
#
# ⚠️ **这两行必须跟着 `AIOPS_GATEWAY_BIND` 走**：脚本在部署前后都拿它做健康检查与
# 回滚判定，绑定换了而这里没换，**每一次部署都会自检失败并回滚**（评审指出）。
# 允许用环境变量覆盖，是为了让"绑定迁移中"的两侧能被分别验证。
HEALTH_HOST=${AIOPS_HEALTH_HOST:-172.18.0.1}
HEALTH=http://$HEALTH_HOST:8788/health
# 公网入口是 api.mall.qushiyun.com，但那只用于业务验收（§5），不放这里做。

usage() {
  sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'
}

die() { printf '%s: %s\n' "$PROG" "$*" >&2; exit 1; }

validate_oci_image() {
  local img=$1
  local LC_ALL=C
  [ -n "$img" ] || return 1
  case $img in
    *[[:space:]]*) return 1 ;;
  esac
  local re='^[A-Za-z0-9][A-Za-z0-9._-]*(:[0-9]{1,5})?/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$'
  [[ "$img" =~ $re ]] || return 1
  local repo_part=${img#*/}
  repo_part=${repo_part%@sha256:*}
  case $repo_part in
    /*|*/|*//*|*..*) return 1 ;;
  esac
  return 0
}
# 暂存目录：同时承载 CD registry 视图与打包内容。尽早创建，因为身份准备在
# 取源码之前就要用到它。
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
STAGE_REGISTRY="$STAGE/registry"
mkdir -p "$STAGE_REGISTRY"
step() { printf '\n== %s ==\n' "$*"; }
info() { printf '   %s\n' "$*"; }

COMMIT=""
ROLLBACK_TO=""
DRY_RUN=0
FORCE_DRAIN=${FORCE_DRAIN:-0}
DRAIN_TIMEOUT_SEC=${DRAIN_TIMEOUT_SEC:-45}
OCI_IMAGE=""
OCI_IMAGE_SET=0
while [ $# -gt 0 ]; do
  case $1 in
    --commit) [ $# -ge 2 ] || die "--commit 需要参数"; COMMIT=$2; shift 2 ;;
    --rollback-to) [ $# -ge 2 ] || die "--rollback-to 需要参数"; ROLLBACK_TO=$2; shift 2 ;;
    --force-drain) FORCE_DRAIN=1; shift ;;
    --oci-image) [ $# -ge 2 ] || die "--oci-image 需要参数"; OCI_IMAGE=$2; OCI_IMAGE_SET=1; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数：$1（-h 看用法）" ;;
  esac
done

if [ -n "$COMMIT" ] && [ -n "$ROLLBACK_TO" ]; then
  die "--commit 与 --rollback-to 只能给一个"
fi
TARGET_COMMIT=${COMMIT:-$ROLLBACK_TO}
[ -n "$TARGET_COMMIT" ] || die "必须给 --commit <sha> 或 --rollback-to <sha>"

case $FORCE_DRAIN in
  0|1) ;;
  *) die "FORCE_DRAIN 必须是 0 或 1，得到：$FORCE_DRAIN" ;;
esac
case $DRAIN_TIMEOUT_SEC in
  ''|*[!0-9]*) die "DRAIN_TIMEOUT_SEC 必须是非负整数秒数，得到：$DRAIN_TIMEOUT_SEC" ;;
esac
if [ "$OCI_IMAGE_SET" = "1" ]; then
  validate_oci_image "$OCI_IMAGE" \
    || die "非法的 --oci-image 引用：$OCI_IMAGE（必须匹配 <registry>/<repo>@sha256:<64hex>，拒绝 :latest、空白与 shell 元字符）"
fi

REPO_ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$REPO_ROOT"

# ---- 0. 环境前置检查 -------------------------------------------------------
# dev-host 用 `python3 -c` 解析 TOML，需要 tomllib（Python 3.11+）。在自托管
# runner 的身份下 PATH 不含 miniconda，裸 python3 会落到 /usr/bin/python3 (3.10)
# 并抛 ModuleNotFoundError。那是「环境不对」，不是「部署失败」——分开报，否则
# 会把人引向错误的排查方向。
step "环境前置检查"
if ! command -v dev-host >/dev/null 2>&1; then
  die "dev-host 不在 PATH。自托管 runner 的 PATH 应含 /home/claude/.local/bin"
fi
if ! dev-host show "$HOST_TARGET" >/dev/null 2>&1; then
  cat >&2 <<'EOF'
环境前置失败：`dev-host show 41` 跑不通。

最可能的原因：python3 解析到 /usr/bin/python3 (3.10)，没有 tomllib。
修法（本机已验证）——把 miniconda 前置到 PATH 再调用本脚本：

  PATH=/home/claude/miniconda3/bin:$PATH deploy/deploy-41.sh ...
EOF
  exit 65
fi
info "dev-host 可用（$(command -v dev-host)）"

# ---- CD 身份：用 CD 专用别名，而不是人工别名 --------------------------------
# dev-host 不做 identity 覆盖（裸 ssh/scp，无 -F），而 `HOME` 对 ssh 无效 ——
# OpenSSH 从 passwd 展开 `~`，`env -i HOME=x` 也照样读 ~/.ssh/config（实测）。
# 所以「隔离 HOME」不是可用的手段；能改变身份的只有 ssh 别名。
#
# 这里不往主清单里加第二条 41 记录 —— 策略规定角色/信任平面/归属只记一处，
# 重复过就是两份记录打架的来源。改为**运行时派生**一份视图：从主清单读全部字段，
# 只把 ssh_alias 换成 CD 别名。角色与归属的唯一真值仍是主清单。
# **默认人工别名**，不是 CD 别名。同一个脚本既服务自动化部署，也服务人工应急回滚；
# 而应急场景恰恰可能是「CD 密钥已被吊销」（CD 出事或被入侵时第一件事就是吊销它）。
# 若默认选 CD 身份，那条应急路径会在最需要它的时候认证失败。
# 自动化路径由 cd.yml 显式设 CD_SSH_ALIAS=aiops-41-cd 选用 CD 身份。
CD_ALIAS=${CD_SSH_ALIAS:-aiops-41}
CANONICAL_REGISTRY=${DEV_HOST_REGISTRY:-$HOME/.config/dev-host/hosts.toml}
[ -r "$CANONICAL_REGISTRY" ] || die "读不到主机清单：$CANONICAL_REGISTRY"

CD_REGISTRY="$STAGE_REGISTRY/hosts.toml"
python3 - "$CANONICAL_REGISTRY" "$CD_REGISTRY" "$CD_ALIAS" <<'PY'
import sys, tomllib
src, dst, alias = sys.argv[1], sys.argv[2], sys.argv[3]
with open(src, 'rb') as f:
    data = tomllib.load(f)
entry = (data.get('hosts') or {}).get('aiops-41')
if not isinstance(entry, dict):
    sys.exit('canonical registry has no [hosts.aiops-41] entry')
view = dict(entry)
view['ssh_alias'] = alias


def render(value):
    """按 TOML 类型写值 —— 不能一律 `str()`。

    这里曾经把每个值都写成 `"%s"`，于是数组类型（`aka = ["41"]`）被写成字符串
    `"['41']"`：再读回来是 str 而不是 list，派生视图与主清单永远不相等，
    dry-run 与真实部署都会在一致性检查那里停住。**非字符串类型不是异常输入**，
    清单本来就允许数组（aliases）、布尔与整数。

    转义要按 TOML 规则做全，不只是反斜杠与引号：控制字符（换行、回车、退格……）
    在单行字符串里是**非法**的，直接写进去会让生成的文件根本解析不了。清单里出现
    `"first\\nsecond"` 是合法的 TOML（解析成一个带换行的字符串），所以渲染必须
    把它写成同样的转义序列，而不是一个物理换行。
    """
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, list):
        return '[' + ', '.join(render(item) for item in value) + ']'
    if isinstance(value, dict):
        # 行内表的**键也要加引号**：`"contact.name"` 是**一个**键，而不加引号的
        # `contact.name` 在 TOML 里是嵌套表，读回来结构与主清单不同。
        return '{ ' + ', '.join('%s = %s' % (quote(k), render(v)) for k, v in value.items()) + ' }'
    raise SystemExit('unsupported registry value type: %r' % (type(value).__name__,))


#: TOML 基本字符串里必须转义的字符。`\n` / `\r` 之类写成转义序列，不能写成物理字符。
_ESCAPES = {
    '\\': '\\\\', '"': '\\"', '\b': '\\b', '\t': '\\t',
    '\n': '\\n', '\f': '\\f', '\r': '\\r',
}


def quote(text):
    out = []
    for ch in text:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append('\\u%04X' % ord(ch))
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


with open(dst, 'w') as f:
    f.write('[hosts.aiops-41]\n')
    for k, v in view.items():
        f.write('%s = %s\n' % (quote(k), render(v)))
PY

# 断言派生视图与主清单除 ssh_alias 外完全一致 —— 这样「唯一真值在主清单」不是
# 靠约定，而是每次运行都验证。
python3 - "$CANONICAL_REGISTRY" "$CD_REGISTRY" <<'PY'
import sys, tomllib
def load(p):
    with open(p, 'rb') as f:
        return (tomllib.load(f).get('hosts') or {}).get('aiops-41', {})
a, b = load(sys.argv[1]), load(sys.argv[2])
diff = {k for k in set(a) | set(b) if k != 'ssh_alias' and a.get(k) != b.get(k)}
if diff:
    sys.exit('CD registry view diverged from the canonical registry: ' + ', '.join(sorted(diff)))
PY
export DEV_HOST_REGISTRY="$CD_REGISTRY"
info "CD 身份别名=$CD_ALIAS（角色/归属来自主清单，已核对一致）"

# 身份断言：dev-host 自己会比对主机公钥，这里只确认角色与归属没变。
host_role=$(dev-host show "$HOST_TARGET" | awk '$1=="role"{print $2}')
host_status=$(dev-host show "$HOST_TARGET" | awk '$1=="status"{print $2}')
[ "$host_role" = "service-host" ] || die "41 角色变了（$host_role），期望 service-host；停下"
[ "$host_status" = "active" ] || die "41 状态是 $host_status，不是 active；停下"
info "41 角色=$host_role 状态=$host_status（写入将需要产物身份）"

# ---- 1. 取出目标 commit ----------------------------------------------------
step "准备 $TARGET_COMMIT 的源码"
git cat-file -e "${TARGET_COMMIT}^{commit}" 2>/dev/null \
  || die "仓库里没有 commit $TARGET_COMMIT（自托管 runner 需要完整 main 历史）"
FULL_SHA=$(git rev-parse "$TARGET_COMMIT^{commit}")
SHORT_SHA=$(git rev-parse --short=12 "$FULL_SHA")
# FULL_SHA/SHORT_SHA 会被插进远端命令（文件名、断言文本）。git rev-parse 的契约是
# 产出 hex，所以实践上安全；但「实践上安全」不该是这里唯一的保证 —— 下面显式断言，
# 把这条不变量变成脚本自己维护的，而不是依赖外部工具当前的行为。
case $FULL_SHA in
  *[!0-9a-f]*) die "commit 解析出了非 hex 的 sha：$FULL_SHA" ;;
esac
case $SHORT_SHA in
  *[!0-9a-f]*) die "short sha 含非 hex 字符：$SHORT_SHA" ;;
esac
info "commit=$FULL_SHA (${SHORT_SHA})"
info "subject=$(git log -1 --format=%s "$FULL_SHA" | cut -c1-70)"

WORK="$STAGE/src"

if [ -z "$OCI_IMAGE" ]; then
  # 用 git archive 取该 commit 的 src/，而不是用工作树 —— 交付物必须是 commit 的
  # 内容，不是某人 checkout 到哪。落地即：src/aiops_diagnostics/...
  git archive "$FULL_SHA" src/aiops_diagnostics | tar -x -C "$STAGE"
  [ -d "$WORK/aiops_diagnostics" ] || die "该 commit 没有 src/aiops_diagnostics"
else
  info "OCI 模式：跳过 src/ 源码导出（不生成/不上传 tarball），OCI_IMAGE=$OCI_IMAGE"
fi

# ---- 1a. 过期审批门禁（只对 --commit；--rollback-to 是有意的回退）--------------
# 场景：commit A 与 B 依次合并，两个 CD run 都停在审批门。审核者先批 B（生产变成 B），
# 之后误批队列里仍在的 A —— A 的 job 拿到并发锁，按**自己的** GITHUB_SHA 部署，
# 生产从 B 退回 A。
#
# 这是把并发控制放到 job 级的代价（评审指出）：job 级锁只保证**串行**，不保证**顺序** ——
# 谁先获批谁先跑，而 workflow 级原本会取消旧的等审批 run，不存在陈旧 run。
# 所以补这道门禁：**目标 commit 若是当前生产版本的祖先，说明它已被更新部署取代，拒绝。**
#
# 只对 --commit 生效。`--rollback-to` 的目的就是部署一个更旧的 commit，那是显式的人为
# 决定，不该被这道门禁挡住。
if [ -z "$ROLLBACK_TO" ]; then
  step "过期审批门禁"
  # `|| CURRENT_VERSION=""` 是必需的：远端 curl 超时会让命令替换非零，而本脚本带
  # `set -e` —— 不兜住就会**因为一次瞬时健康检查失败而中止每一次正常部署**。
  # 读不到版本应当降级为「无法判断」，不是「拒绝部署」。
  CURRENT_VERSION=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
    "curl -s --max-time 6 $HEALTH" | tail -1 \
    | python3 -c 'import json,sys
try:
    print(json.load(sys.stdin).get("version",""))
except Exception:
    print("")' 2>/dev/null) || CURRENT_VERSION=""
  # /health 报的是 12 位短 sha，FULL_SHA 是 40 位 —— 不能直接字符串相等，
  # 否则「同一个 commit 的幂等重跑」会被误判成陈旧并拒绝。统一解析成完整 sha 再比。
  CURRENT_SHA=$(printf '%s' "$CURRENT_VERSION" | sed -n 's/.*+\([0-9a-f]\{7,\}\)$/\1/p')
  if [ -n "$CURRENT_SHA" ]; then
    CURRENT_FULL=$(git rev-parse "${CURRENT_SHA}^{commit}" 2>/dev/null || true)
  else
    CURRENT_FULL=""
  fi
  if [ -z "$CURRENT_SHA" ]; then
    info "读不到 41 当前版本（$CURRENT_VERSION）—— 无法做顺序检查，继续"
  elif [ -z "$CURRENT_FULL" ]; then
    info "41 当前版本 $CURRENT_SHA 不在本仓历史里 —— 无法做顺序检查，继续"
  elif [ "$CURRENT_FULL" = "$FULL_SHA" ]; then
    info "41 已跑该 commit（$SHORT_SHA）—— 幂等重跑，继续"
  elif git merge-base --is-ancestor "$FULL_SHA" "$CURRENT_FULL" 2>/dev/null; then
    cat >&2 <<EOF
拒绝：目标 commit 已被更新部署取代（过期审批）

  本次要部署   $SHORT_SHA（$FULL_SHA）
  41 当前在跑  $(git rev-parse --short=12 "$CURRENT_SHA")（$CURRENT_SHA）

目标 commit 是当前生产版本的**祖先**，说明它之后已经有更新的部署成功过。此刻部署它
等于把生产**回退**到旧版本。这通常意味着：两个 run 都停在审批门，审核者先批了较新的
那个，之后又误批了队列里仍在的旧 run。

已停止，未上传、未写入、未重启。请二选一：
  1. 若确实要停在当前版本 —— 什么都不做，关掉那个旧 run 的审批请求即可；
  2. 若确实要回退到该版本 —— 这是一次**有意的回退**，用显式命令：
       deploy/deploy-41.sh --rollback-to $FULL_SHA
     （--rollback-to 不受本门禁限制，因为它表达的就是"我要回到旧版本"。）
EOF
    exit 1
  else
    info "顺序检查通过（目标 $SHORT_SHA 不是当前 $CURRENT_SHA 的祖先）"
  fi
fi

# ---- 2. 注入 commit 标识 ---------------------------------------------------
# /health 的 version 来自 src/aiops_diagnostics/__init__.py 的 __version__，是个
# 静态 semver —— 部署后无法回答「现在跑的是哪个 commit」。在**暂存副本**上把它
# 改写成 <semver>+<short-sha>，让 /health 能自证。不动工作树。
#
# 版本号的权威来源是仓库根的 `VERSION`。`VERSION`、`pyproject.toml` 与
# `__init__.py` 三处曾经各写各的、从未同步；`tests/test_release_version.py` 现在
# 让它们保持一致。这里仍从 `__init__.py` 取要改写的那一行（因为要精确替换它），
# 但先断言它等于 `VERSION` —— 不一致就让部署停下，而不是把一个过期版本打上部署。
step "注入 commit 标识"
FILE_VERSION=$(git show "$FULL_SHA:VERSION" | tr -d '[:space:]')
[ -n "$FILE_VERSION" ] || die "缺少仓库根 VERSION 文件"
if [ -z "$OCI_IMAGE" ]; then
  INIT="$WORK/aiops_diagnostics/__init__.py"
  [ -f "$INIT" ] || die "缺少 $INIT"
  BASE_VERSION=$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$INIT" | sed -n '1p')
  [ -n "$BASE_VERSION" ] || die "无法从 __init__.py 读出 __version__"
  [ "$BASE_VERSION" = "$FILE_VERSION" ] \
    || die "__version__ ($BASE_VERSION) 与 VERSION ($FILE_VERSION) 不一致 —— 先同步，否则 /health 会自报一个过期版本"
  STAMPED="${BASE_VERSION}+${SHORT_SHA}"
  python3 - "$INIT" "$BASE_VERSION" "$STAMPED" <<'PY'
import re, sys, pathlib
path, base, stamped = sys.argv[1], sys.argv[2], sys.argv[3]
p = pathlib.Path(path)
source = p.read_text(encoding="utf-8")
# 只替换第一个赋值，且要求行首锚定，避免误伤别处的同名子串。
new, n = re.subn(rf'(?m)^__version__ = "{re.escape(base)}"$',
                 f'__version__ = "{stamped}"', source, count=1)
if n != 1:
    sys.exit(f"expected exactly one __version__ line to rewrite, got {n}")
p.write_text(new, encoding="utf-8")
PY
  info "__version__ → $STAMPED"

  # 文件数：部署后用它探测 sync-check 残留污染（--delete 只管目标侧，见 §2）
  EXPECTED_FILES=$(find "$WORK/aiops_diagnostics" -type f -not -path '*__pycache__*' | wc -l | tr -d ' ')
  info "文件数（预期）= $EXPECTED_FILES"
else
  INIT_CONTENT=$(git show "$FULL_SHA:src/aiops_diagnostics/__init__.py" 2>/dev/null || true)
  [ -n "$INIT_CONTENT" ] || die "该 commit 缺少 src/aiops_diagnostics/__init__.py"
  BASE_VERSION=$(printf '%s\n' "$INIT_CONTENT" | sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' | sed -n '1p')
  [ -n "$BASE_VERSION" ] || die "无法从 __init__.py 读出 __version__"
  [ "$BASE_VERSION" = "$FILE_VERSION" ] \
    || die "__version__ ($BASE_VERSION) 与 VERSION ($FILE_VERSION) 不一致 —— 先同步，否则镜像版本核对会失败"
  STAMPED="${BASE_VERSION}+${SHORT_SHA}"
  EXPECTED_FILES=""
  info "OCI 预期版本 → $STAMPED（镜像：$OCI_IMAGE）"
fi

# ---- 3a. 节点制品闸门 ------------------------------------------------------
# 网关不能跑在比它更旧的节点上。
#
# 为什么必须有这道门：ADR-0175 写明工具契约变更**没有灰度窗口** —— 新旧混跑会被两端
# 各自显式拒绝。而 CD 只部署网关（`deploy-41.sh` 里没有一处碰节点），节点是纯手工的。
# 2026-10-30 就是这样坏的：网关 16:20 自动升到 #1210，节点还停在 #1189 之前，
# 管家侧所有工具领授权一律 `403 OPERATOR_TOOL_CONTRACT_OUTDATED`。
#
# 判据**不是**「本次 commit 有没有改节点」—— 那会漏掉跨 commit 的情形：A 改节点、
# B 只改 src，B 的网关照样依赖 A 的节点。这里问的是「目标 commit 的祖先里，**最近一次**
# 改节点的那个 commit 是谁」，然后要求 41 上实际在跑的节点等于它或其后代。
#
# 判据也不靠人申报：读 41 上节点自己的 `AIOPS_NODE_BUILD`（形如 `<commit12>-<jar12>`）。
step "节点制品闸门"
LAST_NODE_COMMIT=$(git log -1 --format=%H "$FULL_SHA" -- services/execution-node 2>/dev/null || true)
if [ -z "$LAST_NODE_COMMIT" ]; then
  info "目标 commit 的祖先里没有改过 services/execution-node 的提交 —— 网关可以单独部署"
else
  # 读**运行中的容器**，不是 `runtime.env`：规程先改 env 再重建容器，中间那一段
  # env 已经指向新节点而旧节点还在跑 —— 读 env 会在这段窗口里误放行。中断在两步之间
  # 时也一样：env 说新、实际在跑的是旧，而这个不一致会一直留着。
  NODE_BUILD=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
    "docker inspect aiops-runtime-node --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | grep -oE '^AIOPS_NODE_BUILD=.*' | cut -d= -f2" \
    | tail -1 | tr -d '[:space:]')
  [ -n "$NODE_BUILD" ] || die "最后一次改节点源码的是 ${LAST_NODE_COMMIT:0:12}，但读不到 41 上的 AIOPS_NODE_BUILD —— 无法判断节点是否已跟上。先部署节点，再重跑 CD。"
  NODE_SHA_PREFIX=${NODE_BUILD%%-*}
  NODE_SHA=$(git rev-parse --verify --quiet "$NODE_SHA_PREFIX^{commit}" || true)
  [ -n "$NODE_SHA" ] || die "41 上的节点构建标识是 $NODE_BUILD，它的 commit 前缀 $NODE_SHA_PREFIX 在本仓里找不到 —— 无法判断先后。先部署由合并修订构建的节点，再重跑 CD。"
  if git merge-base --is-ancestor "$LAST_NODE_COMMIT" "$NODE_SHA"; then
    info "最后一次改节点源码的是 ${LAST_NODE_COMMIT:0:12}，41 上的节点 $NODE_BUILD 已等于或晚于它 —— 放行"
  else
    die "网关不能先于节点上线。
最后一次改节点源码的是 ${LAST_NODE_COMMIT:0:12}，而 41 上的节点是 $NODE_BUILD，早于它。
两者不同版时工具契约会互相拒绝（ADR-0175：没有灰度窗口），管家侧工具会全部 403。
先按 deploy/node-runtime/README.md 从合并修订构建并部署节点，再重跑 CD —— 不要把网关单独送上去。"
  fi
fi

lock_packages() {
  python3 -c '
import sys, tomllib, json
d = tomllib.loads(sys.stdin.read())
print(json.dumps(sorted(
    [p.get("name"), p.get("version")]
    for p in d.get("package", [])
    if p.get("name") and p.get("name") != "aiops-diagnostics"
), sort_keys=True))
' 2>/dev/null || true
}

TARBALL=""
ARTIFACT_SHA=""
REMOTE_TARBALL=""
if [ -z "$OCI_IMAGE" ]; then
  # ---- 3. 打包 + 首层断言 ----------------------------------------------------
  step "打包"
  TARBALL="$STAGE/aiops-sync.tar.gz"
  tar -czf "$TARBALL" -C "$WORK" aiops_diagnostics
  # 先把清单读进变量，再取首行。**不要**写 `tar tzf ... | head -1`：head 读一行即退出，
  # 关掉管道，tar 收到 SIGPIPE 而死；在 `set -o pipefail` 下 141 会被当成脚本失败
  # （实测）。断言本身没错，是取首行的手法会自杀。
  TAR_LIST=$(tar tzf "$TARBALL")
  FIRST=$(printf '%s\n' "$TAR_LIST" | sed -n '1p')
  [ "$FIRST" = "aiops_diagnostics/" ] \
    || die "包内首层是 $FIRST，期望 aiops_diagnostics/（rsync 源会随之错位，停下）"
  ARTIFACT_SHA=$(sha256sum "$TARBALL" | cut -d' ' -f1)
  info "首层=$FIRST"
  info "大小=$(du -h "$TARBALL" | cut -f1)  产物 sha256=${ARTIFACT_SHA:0:16}…"

  # SHORT_SHA 已断言为纯 hex，因此这个路径不含空格或 shell 元字符；它在远端命令里
  # 以未加引号的形式出现（远端块本来就是一段 shell 文本），这条断言是该做法成立的前提。
  REMOTE_TARBALL="/tmp/aiops-sync-${SHORT_SHA}.tar.gz"

  # ---- 3b. 依赖漂移检查 ------------------------------------------------------
  # 产物只含 src/，41 上的依赖环境（/opt/aiops-41/.venv）在机上有它自己的 pyproject/uv.lock。
  # 两者不一致时，restart 会以 ModuleNotFoundError 起不来 —— 服务从 active 掉到 failed。
  #
  # 这一版**检测并拒绝**，不自动在 41 上装依赖：那是一台承载生产、没有 uv 的公司主机，
  # 装依赖属于「改运行环境」，不是「传一次源码」，需要独立决定与独立验证（见本 PR 说明的
  # 「依赖漂移」一节）。宁可停止部署并说清楚，也不把生产交给一个可能起不来的进程。
  #
  # 版本发布按显式选择的目标提交读取 pyproject/uv.lock；下面检查其运行依赖与 41 保持兼容。
  step "依赖漂移检查"
  # **读的是 TARGET_COMMIT 的 manifest，不是当前 checkout。** 回滚场景下两者可能不同：
  # 若拿当前 checkout 去比，只能证明「操作者的工作区与主机一致」，证明不了「要部署的那个
  # commit 与主机环境兼容」—— 于是旧源码会被放进新依赖环境里跑。
  # 从 git 取目标 commit 的这两份文件，与 41 上的比。
  # `pyproject.toml` is compared by its **dependency declarations**, not its bytes.
  #
  # Measured 2026-10-23: a commit that only edited comments and `addopts` in the
  # dev group produced a different sha256 and stopped the deploy — while every
  # dependency list was byte-for-byte identical, on both pyproject and uv.lock.
  # The byte comparison answers "is this the same file", but the question that
  # matters is "will the restart fail to import something", and a comment cannot
  # cause that. Left as it was, every comment edit would wedge CD until someone
  # hand-ran the dependency-update procedure on a production host.
  #
  # `uv.lock` keeps the byte comparison: it is machine-generated, so a differing
  # byte really does mean a different resolved environment.
  # `uv.lock` 的记录里包含本项目的版本号，所以发版会改写它。判据取「解析出的包与版本
  # 集合」并排除本项目 —— 本项目的版本不是任何东西的依赖。
  for spec in "pyproject.toml" "uv.lock"; do
    local_sha=$(git show "$FULL_SHA:$spec" 2>/dev/null | sha256sum | cut -d' ' -f1 || true)
    if [ -z "$local_sha" ]; then
      info "$spec：目标 commit 里没有该文件 —— 跳过（无法比较）"
      continue
    fi
    remote_sha=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
      "sha256sum /opt/aiops-41/$spec 2>/dev/null | cut -d' ' -f1" | tail -1 | tr -d '[:space:]')
    if [ -z "$remote_sha" ]; then
      info "$spec：41 上没有该文件 —— 无法验证依赖一致性（记为已知缺口）"
      continue
    fi
    if [ "$local_sha" != "$remote_sha" ]; then
      if [ "$spec" = "pyproject.toml" ]; then
        # Same question, answered on the declarations instead of the bytes.
        local_deps=$(git show "$FULL_SHA:$spec" 2>/dev/null | python3 -c '
import sys, tomllib, json
d = tomllib.loads(sys.stdin.read())
print(json.dumps({
    "dependencies": d.get("project", {}).get("dependencies", []),
    "optional": d.get("project", {}).get("optional-dependencies", {}),
    "groups": d.get("dependency-groups", {}),
    "requires_python": d.get("project", {}).get("requires-python"),
}, sort_keys=True))
' 2>/dev/null || true)
        remote_deps=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
          "python3 -c 'import sys,tomllib,json;d=tomllib.load(open(\"/opt/aiops-41/pyproject.toml\",\"rb\"));print(json.dumps({\"dependencies\":d.get(\"project\",{}).get(\"dependencies\",[]),\"optional\":d.get(\"project\",{}).get(\"optional-dependencies\",{}),\"groups\":d.get(\"dependency-groups\",{}),\"requires_python\":d.get(\"project\",{}).get(\"requires-python\")},sort_keys=True))'" \
          2>/dev/null | grep -v Pseudo-terminal | tail -1)
        if [ -n "$local_deps" ] && [ -n "$remote_deps" ] && [ "$local_deps" = "$remote_deps" ]; then
          info "pyproject.toml 字节不同，但依赖声明逐项相同（注释/工具配置变更）—— 不构成依赖漂移"
          continue
        fi
      fi
      if [ "$spec" = "uv.lock" ]; then
        # `uv.lock` records the project's own version, so cutting a release rewrites
        # it — and a byte comparison would call that "dependency drift" and stop the
        # deploy of the very release that bumped it. Measured 2026-10-23 on 0.1.0 →
        # 0.2.0: the only changed line was `version = "0.1.0"` → `"0.2.0"`.
        #
        # Compare the resolved package set instead. The version of THIS project is
        # not a dependency of anything here; every other package's version is.
        local_pkgs=$(git show "$FULL_SHA:$spec" 2>/dev/null | lock_packages)
        remote_pkgs=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
          "cat /opt/aiops-41/$spec" 2>/dev/null | grep -v Pseudo-terminal | lock_packages)
        if [ -n "$local_pkgs" ] && [ -n "$remote_pkgs" ] && [ "$local_pkgs" = "$remote_pkgs" ]; then
          info "uv.lock 字节不同，但依赖的包与版本逐项相同（本项目版本号变更）—— 不构成依赖漂移"
          continue
        fi
      fi
      cat >&2 <<EOF
依赖漂移：目标 commit 的 $spec 与 41 上的不一致
  目标 commit ($SHORT_SHA) $local_sha
  41                       $remote_sha

产物只含 src/，不会同步依赖。此时若继续部署，restart 可能因缺包而失败
（服务从 active 掉到 failed）。已停止，未上传、未写入、未重启。

处理方式（不在本脚本范围 —— 它改的是运行环境）：
  按 docs/agents/env-41-dependency-update.md 的人工流程更新 41 的依赖环境，再重跑
  部署。该流程要求备份、editable 守卫与留记录。**不要在这里顺手装包**：
  uv sync 会把 editable 安装换成实体目录，之后 src/ 同步会静默失效
  （import 仍成功，但拿的是旧代码，而 /health 还报新 commit）。
EOF
      exit 1
    fi
    info "$spec 与目标 commit 一致 ✓"
  done
else
  step "OCI 镜像模式检查"
  info "OCI_IMAGE=$OCI_IMAGE"
  info "跳过 src/ 打包与宿主机 .venv 依赖漂移检查（依赖固化在不可变 OCI 镜像中）"
fi

# 备份保留份数（本机侧决定，插值进远端命令）。用环境变量可覆盖，用于验证修剪分支。
KEEP_BACKUPS=${KEEP_BACKUPS:-20}
case $KEEP_BACKUPS in
  ''|*[!0-9]*) die "KEEP_BACKUPS 必须是正整数，得到：$KEEP_BACKUPS" ;;
  0) die "KEEP_BACKUPS=0 会把本次刚建的备份也删掉 —— 重启失败就没有恢复点了" ;;
esac

# ---- 3c. 构造重启前在飞任务排空块（仅标准 --commit 且非 --force-drain 时启用）---
SKIP_DRAIN=0
DRAIN_SKIP_REASON=""
if [ -n "$ROLLBACK_TO" ]; then
  SKIP_DRAIN=1
  DRAIN_SKIP_REASON="rollback-to"
elif [ "$FORCE_DRAIN" = "1" ]; then
  SKIP_DRAIN=1
  DRAIN_SKIP_REASON="force-drain"
fi

read -r -d '' DRAIN_PY_SCRIPT <<'PYDRAIN_BODY' || true
from __future__ import annotations

import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from stat import S_ISREG
from urllib.parse import quote


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            values[k] = v
    return values


def _resolve_db_path() -> Path:
    env_file = Path(os.environ.get("AIOPS_GATEWAY_ENV_FILE", "/etc/aiops-41/gateway.env"))
    env_map = _read_env_file(env_file)
    db_file = (
        os.environ.get("AIOPS_GATEWAY_DATABASE_FILE")
        or env_map.get("AIOPS_GATEWAY_DATABASE_FILE")
        or ""
    ).strip()
    if db_file:
        return Path(db_file)
    gw_data_home = (
        os.environ.get("AIOPS_GATEWAY_DATA_HOME")
        or env_map.get("AIOPS_GATEWAY_DATA_HOME")
        or ""
    ).strip()
    if gw_data_home:
        return Path(gw_data_home) / "gateway.db"
    data_home = (
        os.environ.get("AIOPS_DATA_HOME")
        or env_map.get("AIOPS_DATA_HOME")
        or "/var/lib/aiops-41"
    ).strip()
    return Path(data_home) / "gateway" / "gateway.db"


QUERIES = (
    ("agent_runs", "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')"),
    ("async_jobs", "SELECT COUNT(*) FROM async_jobs WHERE status IN ('queued', 'running')"),
    ("assistant_questions", "SELECT COUNT(*) FROM assistant_questions WHERE status IN ('queued', 'running')"),
    ("health_report_jobs", "SELECT COUNT(*) FROM health_report_jobs WHERE status IN ('queued', 'running')"),
)


def _count_in_flight(db_path: Path) -> tuple[dict[str, int], list[str]]:
    uri = f"file:{quote(str(db_path.resolve()), safe='/')}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as conn:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        counts: dict[str, int] = {}
        missing: list[str] = []
        for table, sql in QUERIES:
            if table not in existing:
                missing.append(table)
                counts[table] = 0
            else:
                counts[table] = int(conn.execute(sql).fetchone()[0])
        return counts, missing


def main() -> int:
    timeout_sec = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
    poll_interval = max(0.05, float(os.environ.get("AIOPS_DRAIN_POLL_INTERVAL", "1.0")))
    db_path = _resolve_db_path()
    try:
        mode = db_path.stat().st_mode
    except FileNotFoundError:
        print(f"in-flight-drain=error reason=db-missing path={db_path}")
        return 1
    except OSError:
        print(f"in-flight-drain=error reason=db-unreadable path={db_path}")
        return 1
    if not S_ISREG(mode) or not os.access(db_path, os.R_OK):
        print(f"in-flight-drain=error reason=db-unreadable path={db_path}")
        return 1
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while True:
        try:
            counts, missing = _count_in_flight(db_path)
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorcode", 0)
            if code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(f"in-flight-drain=timeout reason=db-locked path={db_path}")
                    return 1
                time.sleep(min(poll_interval, remaining))
                continue
            print(f"in-flight-drain=error reason=db-query-failed path={db_path}: {exc}")
            return 1
        total = sum(counts.values())
        if total == 0:
            suffix = f" missing={','.join(missing)}" if missing else ""
            print(
                f"in-flight-drain=ready agent_runs={counts['agent_runs']} "
                f"async_jobs={counts['async_jobs']} "
                f"assistant_questions={counts['assistant_questions']} "
                f"health_report_jobs={counts['health_report_jobs']}{suffix}"
            )
            return 0
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(
                f"in-flight-drain=timeout agent_runs={counts['agent_runs']} "
                f"async_jobs={counts['async_jobs']} "
                f"assistant_questions={counts['assistant_questions']} "
                f"health_report_jobs={counts['health_report_jobs']} "
                f"timeout_sec={timeout_sec:g}"
            )
            return 1
        time.sleep(min(poll_interval, remaining))


raise SystemExit(main())
PYDRAIN_BODY
DRAIN_PY_SCRIPT=${DRAIN_PY_SCRIPT%$'\n'}

if [ "$SKIP_DRAIN" = "1" ]; then
  DRAIN_MODE_DESC="跳过：${DRAIN_SKIP_REASON}"
  IN_FLIGHT_DRAIN_BLOCK="echo \"in-flight-drain=skipped reason=${DRAIN_SKIP_REASON}\""
elif [ -n "$OCI_IMAGE" ]; then
  DRAIN_MODE_DESC="超时 ${DRAIN_TIMEOUT_SEC}s"
  read -r -d '' IN_FLIGHT_DRAIN_BLOCK <<DRAIN_EOF || true
# 重启前在飞任务排空检查（只读 URI 查询 gateway.db）；超时仍有活跃任务则干净中止，不改 container.env 也不重启旧服务。
if [ "\$mutate_rc" = 0 ]; then
  DRAIN_PY=/opt/aiops-41/.venv/bin/python
  [ -x "\$DRAIN_PY" ] || DRAIN_PY=/usr/bin/python3
  if runuser -u aiops41 -- "\$DRAIN_PY" - ${DRAIN_TIMEOUT_SEC} <<'PYDRAIN'
${DRAIN_PY_SCRIPT}
PYDRAIN
  then
    echo "in-flight-drain=passed"
  else
    echo "in-flight-drain=refused"
    exit 1
  fi
fi
DRAIN_EOF
  IN_FLIGHT_DRAIN_BLOCK=${IN_FLIGHT_DRAIN_BLOCK%$'\n'}
else
  DRAIN_MODE_DESC="超时 ${DRAIN_TIMEOUT_SEC}s"
  read -r -d '' IN_FLIGHT_DRAIN_BLOCK <<DRAIN_EOF || true
# 重启前在飞任务排空检查（只读 URI 查询 gateway.db）；超时仍有活跃任务则干净中止，不替换源码也不重启旧服务。
if [ "\$mutate_rc" = 0 ]; then
  if runuser -u aiops41 -- /opt/aiops-41/.venv/bin/python - ${DRAIN_TIMEOUT_SEC} <<'PYDRAIN'
${DRAIN_PY_SCRIPT}
PYDRAIN
  then
    echo "in-flight-drain=passed"
  else
    echo "in-flight-drain=refused"
    rm -rf /tmp/sync-check ${REMOTE_TARBALL} || true
    exit 1
  fi
fi
DRAIN_EOF
  IN_FLIGHT_DRAIN_BLOCK=${IN_FLIGHT_DRAIN_BLOCK%$'\n'}
fi

# 远端块的构造：把它写成一条已引用好的命令交给 dev-host exec（它按 ssh argv 语义
# 转发，需要 shell 语法时必须整体引用）。
#
# 关键：解包前 `rm -rf /tmp/sync-check`。rsync --delete 只删目标侧多出的文件，
# 不管源侧 —— 残留目录会被当成本次内容同步到生产。这是真实踩过的坑（#386）。
if [ -z "$OCI_IMAGE" ]; then
  read -r -d '' REMOTE_CMD <<EOF || true
set -eu
TS=\$(date +%Y%m%d-%H%M%S)
B=/var/backups/aiops-41/backup-\$TS
mkdir -p "\$B/refs"
# 本次备份仍由 root 持有；服务组仅可穿过它到达私有 schema 目录。
chgrp aiops41 "\$B"
chmod 0710 "\$B"
cp -a $REMOTE_SRC "\$B"/
# 清理上一次被 kill 的部署留下的产物。正常路径与回滚路径都会删掉自己的 tar，
# 但**被超时/断线 kill 的那次**删不了 —— 实测留下过 24MB 残留（2026-09-23 钻演）。
#
# **必须排除本次的包**：本次的 tar 在部署命令之前就已上传，用通配全部删除会把它一并
# 删掉，紧接着的解包必然失败（钻演实测：mutate-failed=extract, rsync-src）。
#
# 保留判据是**精确路径相等**，不是「文件名含本次 SHA」：后者会放过一个同 SHA 的
# 陈旧残留（评审指出）—— 那个残留不该存在，且它的内容无从验证。
for stale in /tmp/aiops-sync-*.tar.gz; do
  [ -e "\$stale" ] || continue
  [ "\$stale" = "$REMOTE_TARBALL" ] && continue
  rm -f "\$stale"
done
# 取 /health 的 version 字段。用 python3 解析而不是 grep/sed 搜子串 —— 那种做法会
# 命中响应里任意位置，而判据要的是「version 字段恰好等于期望值」。41 上有 python3。
# 定义放在最前面，因为部署前的基线记录与部署后的自检**必须用同一把尺**：两处解析方式
# 不同时，一次响应格式变化就会把成功的恢复误报成失败。
health_version() {
  curl -s --max-time 6 $HEALTH \
    | python3 -c 'import json,sys
try:
    print(json.load(sys.stdin).get("version",""))
except Exception:
    print("")' 2>/dev/null
}
# 部署前记录当前 /health 报的版本 —— 回滚成功的判据要与它相等，而不是只看 active。
PRE_VERSION=\$(health_version)
[ -n "\$PRE_VERSION" ] || PRE_VERSION='(部署前未能读到版本)'
echo "pre-version=\$PRE_VERSION"

# =====================================================================
# 变更阶段：**所有写操作累积状态，绝不提前退出。**
#
# 远端块带 set -e。若让 rsync/mkdir/cp/chown 里任何一个直接失败退出，控制流就到不了
# 下面的自检与回滚 —— 生产停在「源已换、服务未重启」的半部署状态，本机只看到「状态
# 未知」。这个坑我按实例修过四次（首次 restart、回滚 restart、恢复动作、变更阶段），
# 每次都是同一形状。所以这里改成结构性的：一个阶段累积一个状态，任何非零都汇入同一
# 条恢复路径，不再逐个 if 包。
# =====================================================================
mutate_rc=0
step_failed() { echo "mutate-failed=\$1"; mutate_rc=1; }

rm -rf /tmp/sync-check && mkdir -p /tmp/sync-check || step_failed "prepare-sync-dir"
tar xzf $REMOTE_TARBALL -C /tmp/sync-check || step_failed "extract"
# 候选代码先验实际控制台配置；失败时不替换源码，也不重启旧服务。
if [ "\$mutate_rc" = 0 ]; then
  chown -R aiops41:aiops41 /tmp/sync-check || step_failed "chown-candidate"
  if runuser -u aiops41 -- env PYTHONPATH=/tmp/sync-check /opt/aiops-41/.venv/bin/python - <<'PY'
import os
from dotenv import dotenv_values
from aiops_diagnostics.dify import DifyDslClient, DifyDslSource
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
os.environ.update({k: v for k, v in dotenv_values("/etc/aiops-41/gateway.env", interpolate=False).items() if v is not None})
settings = GatewayServerSettings.from_env()
if settings.dify_console_base_url:
    DifyDslClient(DifyDslSource(settings.dify_console_base_url, "preflight", settings.dify_console_api_key))
PY
  then
    echo "console-preflight=passed"
  else
    echo "console-preflight=refused"
    rm -rf /tmp/sync-check $REMOTE_TARBALL || true
    exit 1
  fi
fi
# 一致备份与副本演练先于源码替换；失败时旧服务继续运行。
if [ "\$mutate_rc" = 0 ]; then
  mkdir -p "\$B/schema" && chmod 0700 "\$B/schema" && chown aiops41:aiops41 "\$B/schema" \
    || step_failed "schema-backup-dir"
  if [ "\$mutate_rc" = 0 ] && runuser -u aiops41 -- env PYTHONPATH=/tmp/sync-check /opt/aiops-41/.venv/bin/python - "\$B/schema/gateway.db" <<'PYSCHEMA'
import dataclasses
import json
import os
import sys
import tempfile
from pathlib import Path
from dotenv import dotenv_values
from aiops_diagnostics.gateway import gateway_db, gateway_schema
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
os.environ.update({k: v for k, v in dotenv_values("/etc/aiops-41/gateway.env", interpolate=False).items() if v is not None})
settings = GatewayServerSettings.from_env()
source = Path(settings.database_file)
# 当前部署必须已有数据库；拼错路径不能被当成空库上线。
report = gateway_schema.rehearse(source, Path(sys.argv[1]))
# validate 会构造路由 store；检查的是演练库，不能在预检中写真实库。
with tempfile.TemporaryDirectory(prefix='schema-settings-') as root:
    trial = Path(root) / 'gateway.db'
    with gateway_db.connection(Path(sys.argv[1]), readonly=True) as original, gateway_db.connection(trial) as target:
        original.backup(target)
    gateway_schema.startup(trial)
    route = settings.chat_route_bindings_file
    if route and Path(route).resolve() != source.resolve():
        raise ValueError('managed routes must share gateway database')
    dataclasses.replace(settings, database_file=trial, chat_route_bindings_file=str(trial) if route else '').validate()
print(json.dumps(report))
PYSCHEMA
  then
    echo "schema-preflight=passed"
  else
    echo "schema-preflight=refused"
    rm -rf /tmp/sync-check $REMOTE_TARBALL || true
    exit 1
  fi
fi
# 真实迁移仍在替换源码前，单事务失败即拒绝；不自动恢复数据库备份。
if [ "\$mutate_rc" = 0 ]; then
  if runuser -u aiops41 -- env PYTHONPATH=/tmp/sync-check /opt/aiops-41/.venv/bin/python - <<'PYMIGRATE'
import os
from dotenv import dotenv_values
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
os.environ.update({k: v for k, v in dotenv_values("/etc/aiops-41/gateway.env", interpolate=False).items() if v is not None})
settings = GatewayServerSettings.from_env()
gateway_schema.startup(settings.database_file)
gateway_schema.integrity(settings.database_file)
PYMIGRATE
  then
    echo "schema-migrate=passed"
  else
    echo "schema-migrate=refused"
    rm -rf /tmp/sync-check $REMOTE_TARBALL || true
    exit 1
  fi
fi
${IN_FLIGHT_DRAIN_BLOCK:-}
rsync -a --delete /tmp/sync-check/aiops_diagnostics/ $REMOTE_SRC/aiops_diagnostics/ || step_failed "rsync-src"

chown -R aiops41:aiops41 $REMOTE_SRC || step_failed "chown"

# restart 也累积：systemctl restart 非零时必须继续走自检/回滚，而不是退出。
# 注意 restart 是异步的：服务起不来时它**常常仍返回 0**（fork 完成即返回），
# 所以「restart 返回 0」不能推出「服务起来了」；真正的判据是下面的 check_ok。
if systemctl restart $SERVICE; then :; else echo "deploy-restart-rc=nonzero"; fi
sleep 5
echo "backup=\$B"

# ---- 自检与自动回滚（都在主机上做）----
# 自检放主机侧，因为回滚只能用主机上的备份做。若自检在本机、回滚在主机，中间网络
# 断了就会分裂成「本机以为失败 / 主机其实已切换」，两边都不确定。判据只取本机也能
# 独立复核的两项：服务 active + /health 含本次 commit 版本。
EXPECT_VERSION="${STAMPED}"
check_ok() {
  # mutate_rc 必须为 0：变更阶段有任何一步失败，即使服务恰好起来了，也不算成功 ——
  # 那意味着源码可能只同步了一部分。
  [ "\$mutate_rc" = "0" ] || return 1
  [ "\$(systemctl is-active $SERVICE)" = "active" ] || return 1
  [ "\$(health_version)" = "\$EXPECT_VERSION" ] || return 1
  return 0
}
if check_ok; then
  echo "selfcheck=passed"
  # 备份修剪是**非关键维护**，放在自检通过之后：放前面的话，一次磁盘/权限问题就会
  # 阻断恢复路径，而修剪失败本身不影响这次部署是否正确。
  #
  # **只删本脚本自己造的备份**：备份名是 backup-<14位时间戳>。人工或别的工具留下的
  # （例如 backup-20260915-pre-621490d 那种带标记的）不在修剪范围 —— 精简磁盘不是删除
  # 别人产物的理由，何况备份正是回滚时要用的。实测中曾把一个人工备份误删，故加此约束。
  LATEST_PATTERN='backup-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]'
  own=\$(ls -1d /var/backups/aiops-41/\$LATEST_PATTERN 2>/dev/null | wc -l)
  others=\$(( \$(ls -1d /var/backups/aiops-41/backup-* 2>/dev/null | wc -l) - own ))
  if [ "\$own" -gt "${KEEP_BACKUPS}" ]; then
    ls -1d /var/backups/aiops-41/\$LATEST_PATTERN 2>/dev/null | sort \
      | head -n "\$((own - ${KEEP_BACKUPS}))" \
      | while read -r old; do rm -rf "\$old"; echo "pruned-backup=\${old##*/}"; done || true
  fi
  [ "\$others" -gt 0 ] && echo "note: \$others non-CD backup(s) present, not pruned"
else
  echo "selfcheck=failed" >&2
  echo "rolling back to \$B ..." >&2
  # 恢复源码，并用部署前版本核实回滚成功。
  # 恢复动作累积状态、不做提前退出：这些命令若失败而 set -e 直接终止，标记就发不出去，
  # 分类器把它当「状态未知」—— 而它其实是「回滚失败」，要人做的事完全不同。
  restore_rc=0
  rsync -a --delete "\$B/src/" $REMOTE_SRC/ || restore_rc=1

  chown -R aiops41:aiops41 $REMOTE_SRC || restore_rc=1
  [ "\$restore_rc" = "0" ] || echo "rollback-restore-rc=nonzero"

  # 判定回滚是否成功必须用与部署前**同一把尺**：服务 active **且** /health 报的
  # 版本等于部署前记录的那个。只看 active 不够 —— systemd 可以是 active 而 HTTP
  # 监听起不来（初始化卡住），那时报 healthy 就是谎报。
  #
  # 所有标记都走 stdout：本机用 $( ) 只捕获 stdout，写 stderr 的标记到不了分类器。
  # restart 用 if 包住：远端块带 set -e，非零的 restart 会直接终止，连标记都发不出。
  if systemctl restart $SERVICE; then :; else echo "rollback-restart-rc=nonzero"; fi
  sleep 5
  # 三个条件缺一不可：恢复动作全部成功 **且** 服务 active **且** /health 版本等于部署前。
  # 恢复动作失败时不能仅凭旧版本号宣告回滚成功。
  if [ "\$restore_rc" = "0" ] \
     && [ "\$(systemctl is-active $SERVICE)" = "active" ] \
     && [ "\$(health_version)" = "\$PRE_VERSION" ]; then
    echo "rollback=restored version=\$PRE_VERSION"
  else
    echo "rollback=also-failed"
    # is-active 用 || true 兜住：服务 inactive 时它非零，set -e 会在这里终止，
    # 下面的标记与清理就都发不出去 —— 而这正是最需要它们被发出去的情形。
    echo "rollback-health=\$(curl -s --max-time 6 $HEALTH || echo '(no response)')"
    echo "rollback-active=\$(systemctl is-active $SERVICE || true)"
  fi
  rm -rf /tmp/sync-check $REMOTE_TARBALL || true
  exit 1
fi

systemctl is-active $SERVICE
curl -s --max-time 6 $HEALTH
rm -rf /tmp/sync-check $REMOTE_TARBALL
EOF
else
  # 受控 OCI 容器镜像切换远端块（不上传 src/ tarball）：
  # 拉取不可变 @sha256 镜像 → 非 root 只读验证 __version__ → 只读在飞排空 →
  # 原子替换 /opt/aiops-41/container.env → systemctl restart + /health 自检 →
  # 失败自动从 $B/container.env.bak 回滚。
  read -r -d '' REMOTE_CMD <<EOF || true
set -eu
TS=\$(date +%Y%m%d-%H%M%S)
B=/var/backups/aiops-41/backup-\$TS
mkdir -p "\$B/refs"
chgrp aiops41 "\$B"
chmod 0710 "\$B"
CONTAINER_ENV=/opt/aiops-41/container.env
CONTAINER_PASSWD=/etc/aiops-41/container.passwd
if [ -f "\$CONTAINER_ENV" ]; then
  cp -a "\$CONTAINER_ENV" "\$B/container.env.bak"
fi
if [ -f "\$CONTAINER_PASSWD" ]; then
  cp -a "\$CONTAINER_PASSWD" "\$B/container.passwd.bak"
fi

health_version() {
  curl -s --max-time 6 $HEALTH \
    | python3 -c 'import json,sys
try:
    print(json.load(sys.stdin).get("version",""))
except Exception:
    print("")' 2>/dev/null
}
PRE_VERSION=\$(health_version)
[ -n "\$PRE_VERSION" ] || PRE_VERSION='(部署前未能读到版本)'
echo "pre-version=\$PRE_VERSION"

if [ -f /etc/aiops-41/docker-config/config.json ]; then
  export DOCKER_CONFIG=/etc/aiops-41/docker-config
fi

OCI_IMAGE='$OCI_IMAGE'
EXPECT_VERSION='${STAMPED}'

# 1) 拉取不可变 @sha256 镜像（未触碰正在运行的服务与 container.env）
if docker pull "\$OCI_IMAGE"; then
  echo "oci-pull=passed"
else
  echo "oci-pull=refused"
  exit 1
fi

# 2) 非 root 只读隔离容器验证镜像内 __version__、OpenSSH 二进制及实际 RUN_UID passwd 映射（ssh -G 离线实测）
RUN_UID=\$(id -u aiops41)
RUN_GID=\$(id -g aiops41)
TMP_PASSWD="/tmp/aiops-41-passwd-\$\$"
trap 'rm -f "\$TMP_PASSWD"' EXIT
cat >"\$TMP_PASSWD" <<PASSWD_EOF
root:x:0:0:root:/root:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
aiops41:x:\${RUN_UID}:\${RUN_GID}:AI-Ops Control Plane:/var/lib/aiops-41:/usr/sbin/nologin
PASSWD_EOF
chmod 0644 "\$TMP_PASSWD"
if SMOKED_RAW=\$(docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=32m \
  --user "\${RUN_UID}:\${RUN_GID}" \
  --security-opt no-new-privileges:true \
  --cap-drop ALL \
  -v "\$TMP_PASSWD":/etc/passwd:ro \
  --entrypoint /opt/aiops/venv/bin/python \
  "\$OCI_IMAGE" \
  -c 'import os, pwd, shutil, subprocess, sys, aiops_diagnostics; missing = [b for b in ("ssh", "scp", "ssh-keygen", "ssh-keyscan") if not shutil.which(b)]; sys.exit("missing-bins:" + ",".join(missing)) if missing else None; pw = pwd.getpwuid(os.getuid()); chk = subprocess.run(["ssh", "-F", "/dev/null", "-G", "127.0.0.1"], capture_output=True, text=True); sys.exit("ssh-uid-check-failed:" + (chk.stderr or chk.stdout).strip()) if (chk.returncode != 0 or not pw.pw_name) else print(aiops_diagnostics.__version__)'); then
  SMOKED_VERSION=\$(printf '%s\n' "\$SMOKED_RAW" | tail -1 | tr -d '[:space:]')
else
  SMOKED_VERSION=""
fi
if [ "\$SMOKED_VERSION" = "\$EXPECT_VERSION" ]; then
  echo "oci-version-check=passed version=\$SMOKED_VERSION"
  echo "oci-runtime-deps=passed"
else
  echo "oci-version-check=refused expected=\$EXPECT_VERSION actual=\$SMOKED_VERSION"
  echo "oci-runtime-deps=refused"
  exit 1
fi

# 3) 只读在飞任务排空检查与 container.env 原子替换
mutate_rc=0
step_failed() { echo "mutate-failed=\$1"; mutate_rc=1; }
${IN_FLIGHT_DRAIN_BLOCK:-}

if [ "\$mutate_rc" = 0 ]; then
  python3 - "\$CONTAINER_ENV" "\$OCI_IMAGE" "\$RUN_UID" "\$RUN_GID" <<'PYCTR' || step_failed "write-container-env"
import os
import sys
from pathlib import Path

env_path = Path(sys.argv[1])
image_ref = sys.argv[2]
run_uid = sys.argv[3]
run_gid = sys.argv[4]

lines = []
found_image = False
existing_keys = set()
if env_path.is_file():
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("IMAGE_REF="):
            if not found_image:
                lines.append(f"IMAGE_REF={image_ref}")
                found_image = True
                existing_keys.add("IMAGE_REF")
        else:
            lines.append(raw)
            if "=" in raw and not raw.lstrip().startswith("#"):
                existing_keys.add(raw.split("=", 1)[0].strip())

defaults = [
    ("ENV_NAME", "41"),
    ("IMAGE_REF", image_ref),
    ("LOCAL_PORT", "8788"),
    ("RUN_UID", run_uid),
    ("RUN_GID", run_gid),
    ("AIOPS_GATEWAY_ROLE", "control-plane"),
]
for key, value in defaults:
    if key == "IMAGE_REF" and found_image:
        continue
    if key not in existing_keys:
        lines.append(f"{key}={value}")

env_path.parent.mkdir(parents=True, exist_ok=True)
tmp_path = env_path.with_name(f".{env_path.name}.next")
tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
os.chmod(tmp_path, 0o644)
os.replace(tmp_path, env_path)
PYCTR
  if [ "\$mutate_rc" = 0 ]; then
    mkdir -p /etc/aiops-41 \
      && cp -f "\$TMP_PASSWD" "\${CONTAINER_PASSWD}.next" \
      && chmod 0644 "\${CONTAINER_PASSWD}.next" \
      && mv -f "\${CONTAINER_PASSWD}.next" "\$CONTAINER_PASSWD" || step_failed "write-container-passwd"
  fi
fi

if systemctl restart $SERVICE; then :; else echo "deploy-restart-rc=nonzero"; fi
sleep 5
echo "backup=\$B"

# 4) /health 自检与失败自动回滚 container.env.bak
check_ok() {
  [ "\$mutate_rc" = "0" ] || return 1
  [ "\$(systemctl is-active $SERVICE)" = "active" ] || return 1
  [ "\$(health_version)" = "\$EXPECT_VERSION" ] || return 1
  return 0
}
if check_ok; then
  echo "selfcheck=passed"
  LATEST_PATTERN='backup-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]'
  own=\$(ls -1d /var/backups/aiops-41/\$LATEST_PATTERN 2>/dev/null | wc -l)
  others=\$(( \$(ls -1d /var/backups/aiops-41/backup-* 2>/dev/null | wc -l) - own ))
  if [ "\$own" -gt "${KEEP_BACKUPS}" ]; then
    ls -1d /var/backups/aiops-41/\$LATEST_PATTERN 2>/dev/null | sort \
      | head -n "\$((own - ${KEEP_BACKUPS}))" \
      | while read -r old; do rm -rf "\$old"; echo "pruned-backup=\${old##*/}"; done || true
  fi
  [ "\$others" -gt 0 ] && echo "note: \$others non-CD backup(s) present, not pruned"
else
  echo "selfcheck=failed" >&2
  echo "rolling back container.env from \$B/container.env.bak ..." >&2
  restore_rc=0
  if [ -f "\$B/container.env.bak" ]; then
    cp -a "\$B/container.env.bak" "\${CONTAINER_ENV}.restore" \
      && mv -f "\${CONTAINER_ENV}.restore" "\$CONTAINER_ENV" || restore_rc=1
  else
    echo "rollback-missing-backup=container.env.bak"
    restore_rc=1
  fi
  if [ -f "\$B/container.passwd.bak" ]; then
    cp -a "\$B/container.passwd.bak" "\${CONTAINER_PASSWD}.restore" \
      && mv -f "\${CONTAINER_PASSWD}.restore" "\$CONTAINER_PASSWD" || restore_rc=1
  fi
  [ "\$restore_rc" = "0" ] || echo "rollback-restore-rc=nonzero"
  if systemctl restart $SERVICE; then :; else echo "rollback-restart-rc=nonzero"; fi
  sleep 5
  if [ "\$restore_rc" = "0" ] \
     && [ "\$(systemctl is-active $SERVICE)" = "active" ] \
     && [ "\$(health_version)" = "\$PRE_VERSION" ]; then
    echo "rollback=restored version=\$PRE_VERSION"
  else
    echo "rollback=also-failed"
    echo "rollback-health=\$(curl -s --max-time 6 $HEALTH || echo '(no response)')"
    echo "rollback-active=\$(systemctl is-active $SERVICE || true)"
  fi
  exit 1
fi

systemctl is-active $SERVICE
curl -s --max-time 6 $HEALTH
EOF
fi

# ---- 4. 干跑出口 -----------------------------------------------------------
if [ "$DRY_RUN" = "1" ]; then
  if [ -n "$OCI_IMAGE" ]; then
    step "dry run（OCI 模式）：以下是将要执行的远端操作，未连接 41"
    info "模式=OCI 不可变镜像切换（不上传 src/ tarball）"
    info "OCI_IMAGE=$OCI_IMAGE"
    info "预期版本=$STAMPED"
    info "预览步骤：1) docker pull 拉取不可变镜像 → 2) 非 root 只读验证 __version__ → 3) 只读在飞任务排空（${DRAIN_MODE_DESC}）→ 4) container.env 原子替换与 systemctl restart → 5) /health 自检与失败自动回滚 container.env.bak"
    cat <<EOF
dev-host exec $HOST_TARGET --allow-service-exec -- '<下面这段>'
$REMOTE_CMD
EOF
    info "dry run 结束：未拉取、未写入、未重启"
    exit 0
  fi
  step "dry run：以下是将要执行的远端操作，未连接 41"
  cat <<EOF
dev-host cp $HOST_TARGET <tarball> --dest $REMOTE_TARBALL --artifact-sha256 $ARTIFACT_SHA

dev-host exec $HOST_TARGET --allow-service-exec -- '<下面这段>'
$REMOTE_CMD
EOF
  info "dry run 结束：未上传、未写入、未重启"
  exit 0
fi

# ---- 5. 上传（产物身份在此强制；OCI 模式不上传 src/ tarball）---------------
if [ -z "$OCI_IMAGE" ]; then
  step "上传产物"
  # --artifact-sha256 让策略门在**这一步**生效：dev-host 会核对载荷 sha，不符即拒
  # （退出 77）。不是靠本脚本自觉声明。
  dev-host cp "$HOST_TARGET" "$TARBALL" --dest "$REMOTE_TARBALL" --artifact-sha256 "$ARTIFACT_SHA"
  info "已上传 $REMOTE_TARBALL（产物身份 $ARTIFACT_SHA 已核对）"
fi

# ---- 6. 远端部署 -----------------------------------------------------------
step "远端部署"
# 超时要够。**超时设短不是更保守，而是更危险**：命令被 kill 在中途时，主机上的
# 自检与回滚块根本没机会跑，生产会停在「源已换、服务未重启」的分裂状态
# （2026-09-23 钻演实测踩到，见 validation.md）。
REMOTE_TIMEOUT=${REMOTE_TIMEOUT:-900}
case $REMOTE_TIMEOUT in
  ''|*[!0-9]*) die "REMOTE_TIMEOUT 必须是正整数秒数，得到：$REMOTE_TIMEOUT" ;;
  0) die "REMOTE_TIMEOUT=0 会让远端命令立即被 kill —— 回滚块没有机会执行" ;;
esac
set +e
REMOTE_OUT=$(dev-host exec "$HOST_TARGET" --allow-service-exec --timeout "$REMOTE_TIMEOUT" -- "$REMOTE_CMD")
REMOTE_RC=$?
set -e
printf '%s\n' "$REMOTE_OUT" | sed 's/^/   /'
BACKUP=$(printf '%s\n' "$REMOTE_OUT" | sed -n 's/^backup=//p' | head -1)
info "备份=$BACKUP"

if [ "$REMOTE_RC" -ne 0 ]; then
  if printf '%s\n' "$REMOTE_OUT" | grep -c '^in-flight-drain=refused$' >/dev/null; then
    if printf '%s\n' "$REMOTE_OUT" | grep -q '^in-flight-drain=error '; then
      printf '部署前无法读取在飞任务状态：请核对 Gateway 数据库路径、访问权限与可读性；未进入切换或重启。\n' >&2
      exit 1
    fi
    cat >&2 <<EOF
部署前在飞任务排空超时被拒（in-flight-drain=refused）：仍有活跃诊断/任务未结束，未替换生产源码或容器配置、未重启服务。
请等待在飞任务结束后重试，或确认业务窗口后显式传入 --force-drain 跳过排空等待。
EOF
    exit 1
  fi
  if printf '%s\n' "$REMOTE_OUT" | grep -c '^oci-pull=refused$' >/dev/null; then
    printf 'OCI 镜像拉取失败（oci-pull=refused）：未修改 container.env、未重启服务。\n' >&2
    exit 1
  fi
  if printf '%s\n' "$REMOTE_OUT" | grep -c '^oci-version-check=refused' >/dev/null; then
    printf 'OCI 镜像 __version__ 核对不匹配（oci-version-check=refused）：未修改 container.env、未重启服务。\n' >&2
    exit 1
  fi
  # 分类逻辑抽在 deploy/classify-remote-result.sh，因为它有三个容易错的判断
  # （远端 set -e、标记写 stderr、只看 active 不看 /health），而那些错法只在
  # 特定分支显现。抽出来才能对每个分支做测试（见 test-rollback-classifier.sh）。
  printf '%s' "$REMOTE_OUT" | REMOTE_RC="$REMOTE_RC" \
    "$REPO_ROOT/deploy/classify-remote-result.sh" "$HOST_TARGET" "$SERVICE" >&2
  exit $?
fi

step "部署后验证"

ACTIVE=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- "systemctl is-active $SERVICE" | tail -1)
[ "$ACTIVE" = "active" ] || die "服务不是 active（$ACTIVE）"
info "服务 active ✓"

LIVE_HEALTH=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- "curl -s --max-time 6 $HEALTH" | tail -1)
# `grep -c >/dev/null`, never `grep -q`: this script runs under `set -o pipefail`,
# and `-q` makes grep exit at the first match — the producer then takes SIGPIPE
# and the pipeline reports 141, so the check reads a match as a miss. Measured
# 2026-10-23: with the match on the first line and 100k lines after it, `-q`
# missed 30 times out of 30. A `/health` body is small today, which is exactly
# why this would have stayed hidden until the day it grew.
printf '%s\n' "$LIVE_HEALTH" | grep -c '"ok":true' >/dev/null || die "/health 未返回 ok:true：$LIVE_HEALTH"
info "/health ok ✓"

# 核心断言：/health 报出的 version 必须含本次 short sha —— 这才叫「证明部署了什么」。
printf '%s' "$LIVE_HEALTH" | grep -c "$SHORT_SHA" >/dev/null \
  || die "/health 的 version 不含本次 commit（$SHORT_SHA）。实际：$LIVE_HEALTH"
info "/health version 含 $SHORT_SHA ✓"

if [ -n "$OCI_IMAGE" ]; then
  LIVE_IMAGE_REF=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
    "grep -E '^IMAGE_REF=' /opt/aiops-41/container.env 2>/dev/null | tail -1 | cut -d= -f2-" \
    | tail -1 | tr -d '[:space:]')
  [ "$LIVE_IMAGE_REF" = "$OCI_IMAGE" ] \
    || die "container.env 的 IMAGE_REF 不一致：远端 ${LIVE_IMAGE_REF:-<空>} vs 预期 $OCI_IMAGE"
  info "container.env IMAGE_REF 一致 ✓"
else
  REMOTE_FILES=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
    "find $REMOTE_SRC/aiops_diagnostics -type f -not -path '*__pycache__*' | wc -l" | tail -1 | tr -d ' ')
  [ "$REMOTE_FILES" = "$EXPECTED_FILES" ] \
    || die "文件数不一致：远端 $REMOTE_FILES vs 预期 $EXPECTED_FILES（疑似 sync-check 残留污染）"
  info "文件数 $REMOTE_FILES == 预期 ✓"

  LOCAL_SHAS=$(cd "$WORK" && find aiops_diagnostics -type f -not -path '*__pycache__*' | sort | xargs sha256sum | awk '{print $1}' | sort)
  REMOTE_SHAS=$(dev-host exec "$HOST_TARGET" --allow-service-exec -- \
    "cd $REMOTE_SRC && find aiops_diagnostics -type f -not -path '*__pycache__*' | sort | xargs sha256sum | awk '{print \$1}' | sort" | sort)
  if [ "$LOCAL_SHAS" = "$REMOTE_SHAS" ]; then
    info "逐文件 sha 一致 ✓"
  else
    die "逐文件 sha 不一致 —— 远端内容与产物不同"
  fi
fi

step "完成"
if [ -n "$OCI_IMAGE" ]; then
  cat <<EOF
   commit   $FULL_SHA ($SHORT_SHA)
   version  $STAMPED
   OCI镜像  $OCI_IMAGE
   备份     $BACKUP

   41 已切换至本 commit 对应的不可变 OCI 镜像。**这不等于业务验收**：§5 的真实端到端仍需业务方
   签发的 thirdSession，按 runbook §5 由人执行。可报告状态：merged_waiting_deploy。
EOF
else
  cat <<EOF
   commit   $FULL_SHA ($SHORT_SHA)
   version  $STAMPED
   备份     $BACKUP
   产物     sha256 $ARTIFACT_SHA

   41 已跑本 commit 的 src/。**这不等于业务验收**：§5 的真实端到端仍需业务方
   签发的 thirdSession，按 runbook §5 由人执行。可报告状态：merged_waiting_deploy。
EOF
fi
