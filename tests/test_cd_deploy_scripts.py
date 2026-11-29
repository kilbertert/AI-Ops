"""CD 部署脚本的形状与分支测试。

为什么这些断言在 Python 里：仓库的确定性检查由 pytest 跑。把 shell 侧的分支测试
接进来，它才会在每次 CI 时执行 —— 否则一段只在真机钻演里跑过的回滚逻辑会慢慢腐掉
（本轮已经发生过：三条 bug 里有两条在钻演中从未触发）。
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from aiops_diagnostics.common.private_files import write_private_text

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_DIR = REPO_ROOT / "deploy"

#: A directory holding a stand-in **named `dev-host`**, so it can shadow the real
#: tool on PATH. The name is load-bearing: `deploy-41.sh` resolves it with
#: `command -v dev-host`, so a file called `dev-host-stub.sh` would never be found —
#: measured, and it made the test silently keep talking to the real host.
DEV_HOST_STUB_DIR = REPO_ROOT / "tests" / "fixtures" / "dev-host-stub"


def _run_bounded(
    argv: list[str], *, cwd: Path, env: dict[str, str], timeout: int
) -> subprocess.CompletedProcess[bytes]:
    """Run ``argv`` and, on timeout, take its **whole process tree** down.

    ``subprocess.run(timeout=…)`` only signals the child it started. That is the
    wrong shape here: the child is `bash`, which starts `dev-host`, which starts
    `ssh`. Killing bash leaves those running, and — because SIGKILL bypasses
    bash's EXIT trap — it also skips the `mktemp -d` staging removal that trap
    does. A timeout would then leak both a process and a staging directory while
    reporting a clean failure. Both halves measured on this repository,
    2026-10-18; caught by review on the first version of this change.

    So: put the child in its own process group and signal the GROUP. `start_new_session`
    is the Python spelling of `setsid`, which makes the child a session and group
    leader, so every descendant inherits the group unless it deliberately leaves.
    SIGTERM first gives bash the chance to run its trap; the SIGKILL after the wait
    covers a child that ignores it.
    """
    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
        raise
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def _run(script: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", str(script), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def test_deploy_scripts_are_present_and_executable() -> None:
    for name in ("deploy-41.sh", "classify-remote-result.sh", "test-rollback-classifier.sh"):
        path = DEPLOY_DIR / name
        assert path.is_file(), f"{name} 缺失"
        assert path.stat().st_mode & 0o111, f"{name} 不可执行"


def test_deploy_scripts_parse() -> None:
    for script in sorted(DEPLOY_DIR.glob("*.sh")):
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["bash", "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, f"{script.name} 语法错误：{result.stderr}"


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub.sh）",
)
def test_remote_block_renders_and_parses() -> None:
    """远端块是**生成**出来的（heredoc 展开），所以静态 `bash -n` 看不到它。

    这一条把 dry-run 的输出取出来单独做语法检查 —— 本轮就是这样抓到一个只在实际
    渲染后才出现的错误：heredoc 里写的函数用 `$1` 而没有转义，bash 在**本机**展开它，
    于是 `set -u` 下报 unbound variable。静态检查看不到，因为它那时还只是一段字符串。

    **跑在 `dev-host` 替身上，不是真主机上。** 脚本在渲染远端块之前要做六次
    `dev-host` 往返（健康探针、参考资料存在性、两份依赖哈希）。对着真 41 每次约
    4.4 秒（2026-10-22 实测），合计 28 秒 —— 而这一条要验的是「块渲染出来能不能解析」，
    不需要知道生产此刻在跑哪个版本。那六次读是**提问的成本**，不是被测物。

    替身保真度是可核对的，不是自称的：经它渲染出的块与对着真主机渲染出的块
    **逐字节相同**（152 行，`cmp` 通过；复核方式见 `tests/fixtures/dev-host-stub.sh`）。
    这也正是本仓 ADR 0030 与 1.7.27 下发的那条判据 —— 替身必须比现实更苛刻或同样苛刻，
    否则测试绿得没有意义。

    于是这条在 CI 上也跑得起来了：原先它 `skipif` 依赖本机有 `dev-host`，
    在 GitHub-hosted runner 上永远跳过 —— 一个**只在开发机上执行**的形状检查。

    ⚠️ `timeout` 是必需的，不是保险。这条是本仓**唯一**把外部工具（`bash deploy-41.sh`）
    拉起来却没有时限的 subprocess 调用 —— AST 扫描 `tests/`：46 处 subprocess，
    33 处无 timeout，其中只有这一条拉起外部工具，其余是 `git`/本机 python 之类本机快命令。
    它一旦挂住，CI 只能等 job 的 `timeout-minutes: 20` 才失败 —— 20 分钟里没有任何输出
    告诉人卡在哪。

    ⚠️ 用的是 `_run_bounded` 而不是 `subprocess.run(..., timeout=…)`：后者只杀它
    直接起的那个子进程；且 SIGKILL 会跳过 bash 的 EXIT trap，于是 `mktemp -d` 的暂存
    目录也留在盘上。拒绝要拒绝得干净。
    """
    repo = DEPLOY_DIR.parent
    # The stub shadows the real `dev-host` by sitting earlier on PATH. Everything
    # else on PATH is untouched, so the script still finds git/python3/curl.
    stub_dir = DEV_HOST_STUB_DIR
    result = _run_bounded(  # noqa: S603 - fixed argv, no shell
        ["bash", str(DEPLOY_DIR / "deploy-41.sh"), "--commit", "HEAD", "--dry-run"],
        cwd=repo,
        timeout=300,
        env={
            **os.environ,
            "PATH": f"{stub_dir}:/home/claude/miniconda3/bin:{os.environ.get('PATH', '')}",
            # The script also reads a host registry before it renders anything, and
            # a GitHub-hosted runner has none — that was the second reason this test
            # never ran in CI. The fixture carries the shape of the real `[hosts.aiops-41]`
            # entry (see its header); only the fields the script parses are present.
            "DEV_HOST_REGISTRY": str(stub_dir / "hosts.toml"),
        },
    )
    # 部署脚本里有中文；`cut -c` 之类会从多字节字符中间截断。用 errors="replace"
    # 避免因为输出层的一个坏字节让整条检查失败 —— 我们要查的是结构，不是编码。
    stdout = result.stdout.decode("utf-8", errors="replace")
    stderr = result.stderr.decode("utf-8", errors="replace")
    assert result.returncode == 0, f"dry-run 失败：\n{stdout}\n{stderr}"
    # 取出 dev-host exec 与 dry-run 结束之间的那段（就是将要发给主机的脚本）
    lines = stdout.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("dev-host exec"))
    end = next(i for i, line in enumerate(lines) if "dry run 结束" in line)
    block = "\n".join(lines[start + 1 : end])
    assert "mutate_rc" in block, "远端块缺少变更阶段的状态累积"
    assert block.count("health_version()") == 1, "health_version 应只定义一次"
    checked = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", "-n", "/dev/stdin"], input=block, capture_output=True, text=True, check=False
    )
    assert checked.returncode == 0, f"生成的远端块语法错误：{checked.stderr}"


def test_set_e_guard_requires_escaped_positional() -> None:
    """heredoc 里定义的函数若用 `$1` 而不转义，bash 会在本机展开它。

    本轮踩到过：`step_failed() { echo "mutate-failed=$1"; ... }` 写在未加引号的 heredoc
    里，`set -u` 下 dry-run 直接 unbound。静态 `bash -n` 看不到 —— 那时它只是字符串。
    """
    source = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    start = source.index("read -r -d '' REMOTE_CMD")
    end = source.index("\nEOF", start)
    block = source[start:end]
    for line in block.split("\n"):
        stripped = line.strip()
        # 只看字符串字面量里的 $N（函数体里的裸 $1 在 heredoc 内会被本机展开）
        if "echo" in stripped and re.search(r'"[^"]*\$[1-9]', stripped) and "\\$" not in stripped:
            pytest.fail(f"heredoc 内的位置参数未转义，会在本机展开：{stripped}")


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck 未安装")
def test_deploy_scripts_pass_shellcheck() -> None:
    scripts = [str(p) for p in sorted(DEPLOY_DIR.glob("*.sh"))]
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["shellcheck", *scripts], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"shellcheck 失败：\n{result.stdout}\n{result.stderr}"


def test_rollback_classifier_branches() -> None:
    """回滚分类器的 7 个分支必须全部通过。

    单独跑一次这个测试，是为了让「回滚判定」的每条分支都在 CI 里有名字 ——
    其中 restart-非零 与 标记走 stderr 两条，真机钻演从未触发过。
    """
    result = _run(DEPLOY_DIR / "test-rollback-classifier.sh")
    assert result.returncode == 0, f"回滚分类器分支测试失败：\n{result.stdout}\n{result.stderr}"
    assert "0 失败" in result.stdout


def test_classifier_markers_match_deploy_emitters() -> None:
    """主机发出的标记集合，必须覆盖分类器读取的标记集合。

    两边各写一份字符串字面量 —— 正是这个仓一直在打的「两处实现会漂移」。这里用一条
    断言把它钉住：分类器读什么，主机就必须发什么。
    """
    deploy = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    classify = (DEPLOY_DIR / "classify-remote-result.sh").read_text(encoding="utf-8")
    for marker in ("rollback=restored", "rollback=also-failed", "rollback-health=", "rollback-active="):
        assert marker in classify, f"分类器未读取 {marker}"
        assert marker in deploy, f"主机未发出分类器读取的 {marker}"


def test_routing_window_refuses_values_that_would_reach_the_remote_shell() -> None:
    """取数脚本的四个环境变量都会被嵌进远端命令，逐个按形状拒。

    它平时只跑默认值，所以这些分支靠人跑到的那一天，就是它出错的那一天。
    换行单独测：`grep -E` 是逐行匹配的，「合法首行 + 换行 + 命令」会在正则那关通过，
    而远端 shell 会执行第二行。
    """
    script = DEPLOY_DIR / "routing-window.sh"
    window = "2026-10-01T00:00:00+00:00"
    cases = [
        ("AIOPS_41_SERVICE", "aiops-gateway-41; id"),
        ("AIOPS_41_HOST", "host && id"),
        ("AIOPS_41_DB", "/var/lib/x.db; id"),
        ("AIOPS_41_PY", "/usr/bin/python\nid"),
        ("AIOPS_41_PY", "/usr/bin/python\r\nid"),
    ]
    for name, value in cases:
        env = {**os.environ, name: value}
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["bash", str(script), window], capture_output=True, text=True, check=False, env=env
        )
        assert result.returncode == 2, f"{name}={value!r} 未被拒绝：{result.stdout}"


def test_routing_window_refuses_an_impossible_window_start() -> None:
    """形状对不等于时刻存在：不在日历上的值会被拒，而不是静默算窄窗口。

    那个值会按**文本**与 created_at 比较，所以一个存不存在的月份不会报错，
    只会让窗口悄悄变一个宽度。
    """
    script = DEPLOY_DIR / "routing-window.sh"
    for value in ("2026-13-01T02:00:00+00:00", "2026-10-01T25:00:00+00:00", "不是时间"):
        result = _run(script, value)
        assert result.returncode == 2, f"{value!r} 未被拒绝：{result.stdout}"
    for value in ("2026-10-01T02:00:00+08:00", "2026-10-01", "2026-10-01T02:00:00Z"):
        result = _run(script, value)
        assert result.returncode == 2, f"{value!r} 未被拒绝（只收 UTC 的 +00:00 形状）"


def test_routing_window_says_what_it_observed(tmp_path: Path) -> None:
    """无指标行时说「无法据此判断网关是否处理过请求」，不说「没处理过请求」。

    `/health` 与媒体路由不写指标行，所以空窗口与「有流量但不进这张表」不可分。
    这条断言的是一条措辞纪律：只陈述观测到的事实。
    """
    source = (DEPLOY_DIR / "routing-window.sh").read_text(encoding="utf-8")
    assert "据此无法判断网关是否处理过请求" in source
    assert "网关没有处理过请求" not in source


def test_cd_excludes_retired_runtime_references() -> None:
    assert "REFERENCE_FILES" not in (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# CD registry 派生：类型必须原样往返
# --------------------------------------------------------------------------


def _registry_renderer() -> str:
    """取出 deploy-41.sh 里那段派生脚本的**真实源码**。

    不复制一份 Python 到测试里 —— 那样测的是副本，脚本改了测试不会红。
    """
    script = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    match = re.search(
        r"python3 - \"\$CANONICAL_REGISTRY\" \"\$CD_REGISTRY\" \"\$CD_ALIAS\" <<'PY'\n(.*?)\nPY\n",
        script,
        re.DOTALL,
    )
    assert match is not None, "deploy-41.sh 里找不到派生 registry 的那段 heredoc"
    return match.group(1)


def _render_registry(tmp_path: Path, canonical_text: str) -> dict[str, object]:
    """把一段主清单喂给 `deploy-41.sh` 里**真实**的派生脚本，读回派生视图。"""
    source = tmp_path / "canonical.toml"
    source.write_text(canonical_text, encoding="utf-8")
    derived = tmp_path / "derived.toml"

    namespace: dict[str, object] = {"__name__": "registry_renderer"}
    saved = sys.argv
    sys.argv = ["renderer", str(source), str(derived), "aiops-41-cd"]
    try:
        exec(compile(_registry_renderer(), "<deploy-41.sh>", "exec"), namespace)  # noqa: S102
    finally:
        sys.argv = saved

    import tomllib

    with derived.open("rb") as handle:
        return tomllib.load(handle)["hosts"]["aiops-41"]


def test_registry_view_round_trips_non_string_types(tmp_path: Path) -> None:
    """派生视图必须**类型无损**：数组还是数组，布尔还是布尔。

    这里曾经把每个值都写成 `"%s"`，于是清单里的 `aka = ["41"]`（数组）被写成
    字符串 `"['41']"`，读回来是 str —— 派生视图与主清单永远不相等，dry-run 与
    真实部署都会停在一致性检查。它不是 M3 的问题，但它阻断每一次部署。
    """
    view = _render_registry(
        tmp_path,
        "[hosts.aiops-41]\n"
        'aka = ["41", "gateway-41"]\n'
        'ssh_alias = "manual-41"\n'
        'role = "service-host"\n'
        "write_gate = true\n"
        "retries = 3\n"
        "timeout = 2.5\n",
    )
    assert view["aka"] == ["41", "gateway-41"], "数组被写成了字符串"
    assert isinstance(view["aka"], list)
    assert view["write_gate"] is True
    assert view["retries"] == 3
    assert view["timeout"] == 2.5
    assert view["ssh_alias"] == "aiops-41-cd"


def test_registry_view_escapes_control_characters(tmp_path: Path) -> None:
    """控制字符必须写成转义序列，不能写成物理字符。

    主清单里的 `"first\\nsecond"` 是**合法 TOML**：解析出来是一个带换行的字符串。
    旧渲染把这个换行原样写进单行字符串 —— TOML 不允许，派生文件根本解析不了，
    于是部署与回滚都停在那条一致性检查上。
    """
    view = _render_registry(
        tmp_path,
        "[hosts.aiops-41]\n"
        'aka = ["first\\nsecond", "tab\\there", "back\\bspace", "cr\\rhere"]\n'
        'note = "quote \\" and backslash \\\\"\n',
    )
    assert view["aka"] == ["first\nsecond", "tab\there", "back\bspace", "cr\rhere"]
    assert view["note"] == 'quote " and backslash \\'


def test_registry_view_quotes_dotted_inline_table_keys(tmp_path: Path) -> None:
    """行内表的键要加引号：`"contact.name"` 是**一个**键，不是嵌套表。"""
    view = _render_registry(
        tmp_path,
        '[hosts.aiops-41]\nmeta = { "contact.name" = "ops", "with space" = "x" }\n',
    )
    assert view["meta"] == {"contact.name": "ops", "with space": "x"}


def _dependency_signature(text: str) -> str:
    """`pyproject.toml` 里**决定 restart 能否 import 成功**的那部分，规范化后成串。

    用真解析器而不是正则：注释、空行、键序、`addopts` 都不该影响它 —— 那正是本条
    规则要区分的东西。
    """
    import json
    import tomllib

    data = tomllib.loads(text)
    project = data.get("project", {})
    return json.dumps(
        {
            "dependencies": project.get("dependencies", []),
            "optional": project.get("optional-dependencies", {}),
            "groups": data.get("dependency-groups", {}),
            "requires_python": project.get("requires-python"),
        },
        sort_keys=True,
    )


def test_dependency_drift_ignores_comment_only_changes() -> None:
    """注释与工具配置的改动不是依赖漂移。

    实测 2026-10-23：一次只改注释与 `addopts` 的提交让 `pyproject.toml` 的 sha256
    变了，`deploy-41.sh` 因此停止部署 —— 而 pyproject 与 uv.lock 里每一条依赖都
    逐字节相同。判据问的是「restart 会不会缺包」，注释回答不了这个问题；按字节比
    下去，**每一次改注释都会把 CD 卡到有人去生产机上手工跑依赖更新为止**。

    这条测试钉住两件事：注释不影响签名，而**真的改依赖仍然影响**。只钉前一半会让
    「签名恒为空」也通过。
    """
    base = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    commented = base + "\n# a new comment that changes the bytes but not the deps\n"
    assert commented != base
    assert _dependency_signature(commented) == _dependency_signature(base)

    # 对照组：真的加一条运行期依赖必须被看出来，否则上面那半条只是「函数恒返回同值」。
    changed = base.replace('  "redis>=5.2,<7",', '  "redis>=5.3,<7",', 1)
    assert changed != base, "fixture drifted: pyproject no longer contains the redis pin this test edits"
    assert _dependency_signature(changed) != _dependency_signature(base)


def test_deploy_compares_pyproject_by_declarations_not_bytes() -> None:
    """`deploy-41.sh` 的依赖漂移门对 pyproject 用语义比较，对 uv.lock 仍用字节。

    uv.lock 是机读产物：差一个字节就是不同的解析结果，所以那条比较不该改。
    pyproject 是人写的：注释与工具配置住在这里，用字节比会把它们误判成依赖变化。
    """
    source = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    assert 'if [ "$spec" = "pyproject.toml" ]; then' in source
    assert "tomllib" in source, "语义比较没被写进脚本"
    # uv.lock 仍在同一循环里按 sha256 比，不能被顺手一起放宽。
    assert 'for spec in "pyproject.toml" "uv.lock"; do' in source


def test_deploy_compares_uv_lock_by_resolved_packages() -> None:
    """`uv.lock` 里的本项目版本号变更不是依赖漂移。

    `uv.lock` 的记录含 `name = "aiops-diagnostics"` + `version`，所以发版会改写它。
    按字节比会把「发布 0.2.0」判成依赖漂移，**拦住这次发布的部署**——实测 2026-10-23：
    0.1.0 → 0.2.0 时 `uv.lock` 唯一的改动就是那行 version。

    判据仍是严格的：除本项目外，每个包的 name+version 都必须相同。
    """
    import json
    import tomllib

    def packages(text: str) -> str:
        data = tomllib.loads(text)
        return json.dumps(
            sorted(
                [p.get("name"), p.get("version")]
                for p in data.get("package", [])
                if p.get("name") and p.get("name") != "aiops-diagnostics"
            ),
            sort_keys=True,
        )

    lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    bumped = lock.replace(
        'name = "aiops-diagnostics"\nversion = "', 'name = "aiops-diagnostics"\nversion = "9.9.9"  # was 0'
    )
    assert bumped != lock
    assert packages(bumped) == packages(lock), "本项目版本号变更不应改变包集合"

    # 对照组：真依赖的版本变了必须被看出来，否则上面那半条只是「函数恒返回同值」。
    assert '"redis"' in lock or "name = 'redis'" in lock or 'name = "redis"' in lock
    changed = lock.replace('name = "redis"\nversion = "', 'name = "redis"\nversion = "9.9.9"  # was 0')
    assert changed != lock, "fixture drifted: uv.lock no longer pins redis in the expected shape"
    assert packages(changed) != packages(lock)


def test_deploy_compares_uv_lock_semantically() -> None:
    """`deploy-41.sh` 里 uv.lock 必须**真的**走语义比较，而不是只在注释里说。

    第一版这条只查 `"lock_packages()" in source` —— 把调用处改成 `if false` 仍然
    全绿，因为定义还在。**查字符串存在是假绿**：它看不见「这段代码会不会被执行」。
    所以这里跑脚本里**实际的** `lock_packages`，用两份锁喂它。
    """
    import json
    import re
    import subprocess

    source = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    match = re.search(r"^lock_packages\(\) \{\n(.*?)^\}$", source, re.M | re.S)
    assert match, "deploy-41.sh 里找不到 lock_packages 函数"

    lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    own = 'name = "aiops-diagnostics"\nversion = "'
    dep = 'name = "redis"\nversion = "'
    bumped = lock.replace(own, own + "9.9.9")
    changed = lock.replace(dep, dep + "9.9.9")

    def run(text: str) -> str:
        script = "\n".join(
            line[2:] if line.startswith("  ") else line for line in match.group(1).splitlines()
        )
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["bash", "-c", script], input=text, capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    same = run(lock)
    assert same, "lock_packages 对真实 uv.lock 没有输出"
    assert json.loads(same) == json.loads(run(bumped)), "本项目版本号变更被判成了包集合变化"
    assert json.loads(same) != json.loads(run(changed)), "真依赖版本变更没有被看出来"


# --------------------------------------------------------------------------
# 节点制品闸门：网关不能先于节点上线
# --------------------------------------------------------------------------
def test_the_gate_keys_on_the_last_node_change_not_this_commit() -> None:
    """判据是「祖先里**最近一次**改节点的 commit」，不是「本次 commit 改没改节点」。

    后者会漏掉跨 commit 的情形：A 改节点、B 只改 src，B 的网关照样依赖 A 的节点。
    2026-10-30 的事故正是「同一次变更改了两侧」，但拆成两次合并也一样会坏。
    """
    source = (DEPLOY_DIR / "deploy-41.sh").read_text(encoding="utf-8")
    assert 'git log -1 --format=%H "$FULL_SHA" -- services/execution-node' in source
    # 判据不靠人申报，读**运行中容器**的构建标识 —— 不是 runtime.env：
    # 规程先改 env 再重建容器，读 env 会在那个窗口里误放行（review 指出）。
    assert "AIOPS_NODE_BUILD" in source
    assert "docker inspect aiops-runtime-node" in source
    assert "/etc/aiops-node-runtime/runtime.env 2>/dev/null | cut -d= -f2" not in source
    assert "git merge-base --is-ancestor" in source
    # 闸门必须在打包/远端执行之前 —— 先停下，不把网关送上去。
    gate = source.index("节点制品闸门")
    assert gate < source.index('step "打包"')


def test_the_gate_accepts_equal_or_newer_nodes_and_rejects_older_ones(tmp_path: Path) -> None:
    """方向最容易写反：节点**等于或晚于**目标放行，**早于**目标拒绝。

    用真实 git 验语义，不是读脚本文本 —— 这条判据的全部风险就在 `--is-ancestor`
    的参数顺序上。
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True
        ).stdout.strip()

    git("init", "-q", "-b", "work")
    # 用 commit-tree 而不是 `git commit`：本机装了服务端策略钩子，`git commit` 会被
    # 「canonical checkout 不做任务工作」拦下 —— 而这条测试要的是**历史形状**，
    # 不是一次真实的提交动作。plumbing 命令不触发钩子。
    (repo / "a.txt").write_text("a\n")
    git("add", ".")
    first = git("commit-tree", git("write-tree"), "-m", "first")
    git("update-ref", "refs/heads/work", first)
    (repo / "b.txt").write_text("b\n")
    git("add", ".")
    second = git("commit-tree", git("write-tree"), "-p", first, "-m", "second")
    git("update-ref", "refs/heads/work", second)

    def accepted(target: str, node: str) -> bool:
        return (
            subprocess.run(
                ["git", "merge-base", "--is-ancestor", target, node], cwd=repo, check=False
            ).returncode
            == 0
        )

    assert accepted(first, first), "节点与目标同一提交必须放行"
    assert accepted(first, second), "节点晚于目标必须放行"
    assert not accepted(second, first), "节点早于目标必须拒绝"


@pytest.mark.parametrize(
    "url,allowed",
    [("http://dify.invalid:10008", False), ("http://127.0.0.1:15001", True), ("https://dify.invalid", True)],
)
def test_console_preflight_stops_before_production_mutation(tmp_path, url, allowed):
    source = (DEPLOY_DIR / "deploy-41.sh").read_text()
    start = source.index("# 候选代码先验实际控制台配置")
    end = source.index("# 一致备份与副本演练先于源码替换", start)
    block = source[start:end].replace("\\$", "$")
    config = tmp_path / "gateway.env"
    config.write_text(
        f"AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL={url}\n"
        "AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY=synthetic\n"
        f"AIOPS_GATEWAY_SERVER_CONFIG_FILE={tmp_path / 'production.env'}\n"
    )
    # #973 起 from_env 对点名文件先过权限闸：0644 的桩文件会让预检因错误原因被拒。
    write_private_text(tmp_path / "production.env", "# synthetic\n")
    block = block.replace("/etc/aiops-41/gateway.env", str(config))
    block = block.replace('chown -R aiops41:aiops41 /tmp/sync-check || step_failed "chown-candidate"', ":")
    block = block.replace(
        "runuser -u aiops41 -- env PYTHONPATH=/tmp/sync-check /opt/aiops-41/.venv/bin/python",
        f"env PYTHONPATH={shlex.quote(str(REPO_ROOT / 'src'))} {shlex.quote(sys.executable)}",
    )
    block = block.replace("rm -rf /tmp/sync-check $REMOTE_TARBALL || true", ":")
    marker = tmp_path / "production-mutated"
    result = subprocess.run(
        ["bash", "-eu"],
        input=f"mutate_rc=0\n{block}\ntouch {shlex.quote(str(marker))}\n",
        env={k: v for k, v in os.environ.items() if not k.startswith("AIOPS_")},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert (result.returncode == 0) is allowed, result.stderr
    assert marker.exists() is allowed
    assert ("console-preflight=refused" in result.stdout) is not allowed


@pytest.mark.parametrize("failure", ["none", "wrong-file", "backup", "migrate", "integrity"])
def test_schema_preflight_and_migration_gate_real_database(tmp_path, failure):
    """执行真实远端片段和 SQLite；拒绝发生在源码替换前，原库不能被副本覆盖。"""
    import sqlite3
    from contextlib import closing

    from gateway.test_database_initialization import LEGACY_DIFY
    from gateway.test_gateway_schema import snapshot

    from aiops_diagnostics.gateway import gateway_schema as schema

    source = (DEPLOY_DIR / "deploy-41.sh").read_text()
    start = source.index("# 一致备份与副本演练先于源码替换")
    end = source.index("rsync -a --delete /tmp/sync-check/aiops_diagnostics/", start)
    block = source[start:end].replace("\\$", "$")
    backup_root, data = tmp_path / "backup", tmp_path / "gateway.db"
    with closing(sqlite3.connect(data)) as db:
        db.execute("CREATE TABLE other (x)" if failure == "wrong-file" else LEGACY_DIFY)
    before = snapshot(data)
    config = tmp_path / "gateway.env"
    config.write_text(
        f"AIOPS_GATEWAY_DATABASE_FILE={data}\n"
        f"AIOPS_GATEWAY_SERVER_CONFIG_FILE={tmp_path / 'production.env'}\n"
    )
    write_private_text(tmp_path / "production.env", "# synthetic\n")
    block = block.replace("/etc/aiops-41/gateway.env", str(config))
    block = block.replace(
        "runuser -u aiops41 -- env PYTHONPATH=/tmp/sync-check /opt/aiops-41/.venv/bin/python",
        f"env PYTHONPATH={shlex.quote(str(REPO_ROOT / 'src'))} {shlex.quote(sys.executable)}",
    )
    block = block.replace('chown aiops41:aiops41 "$B/schema"', ":")
    block = block.replace("rm -rf /tmp/sync-check $REMOTE_TARBALL || true", ":")
    if failure == "backup":
        (backup_root / "schema").mkdir(parents=True)
        (backup_root / "schema/gateway.db").write_text("existing backup")
    if failure in {"migrate", "integrity"}:
        needle = (
            "gateway_schema.startup(settings.database_file)"
            if failure == "migrate"
            else "gateway_schema.integrity(settings.database_file)"
        )
        block = block.replace(needle, "raise RuntimeError('synthetic failure')")
    marker = tmp_path / "production-mutated"
    result = subprocess.run(
        ["bash", "-eu"],
        input=f"B={shlex.quote(str(backup_root))}\nmutate_rc=0\n"
        "step_failed() { mutate_rc=1; }\n" + block + f"\ntouch {shlex.quote(str(marker))}\n",
        env={k: v for k, v in os.environ.items() if not k.startswith("AIOPS_")},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert (result.returncode == 0) == (failure == "none"), result.stdout + result.stderr
    assert marker.exists() == (failure == "none")
    if failure not in {"none", "integrity"}:
        assert snapshot(data) == before
    else:
        # 真迁移已提交后，后续失败也不能把库自动退回旧备份。
        assert snapshot(data)[1] == schema.VERSION
    if failure not in {"backup", "wrong-file"}:
        assert snapshot(backup_root / "schema/gateway.db") == before


@pytest.mark.parametrize("mask", ["027", "077"])
def test_schema_backup_permissions_do_not_depend_on_umask(tmp_path, mask):
    """执行真实权限片段；账号映射只用于无特权测试，不冒充跨账号访问验收。"""
    source = (DEPLOY_DIR / "deploy-41.sh").read_text()
    start = source.index('mkdir -p "\\$B/refs"')
    end = source.index('cp -a $REMOTE_SRC "\\$B"/', start)
    parent_block = source[start:end].replace("\\$", "$")
    start = source.index('  mkdir -p "\\$B/schema"')
    end = source.index('  if [ "\\$mutate_rc" = 0 ] && runuser', start)
    schema_block = source[start:end].replace("\\$", "$")
    ancestor = tmp_path / "backups"
    ancestor.mkdir(mode=0o700)
    backup = ancestor / "this-deployment"
    calls = tmp_path / "ownership-calls"
    # 权限命令真实执行；只把部署账户/组映射到当前账号，严格限制参数和目标。
    shell = """
chgrp() {
  [ "$#" = 2 ] && [ "$1" = aiops41 ] && [ "$2" = "$B" ] || return 1
  printf 'group\n' >> "$CALLS"
  command chgrp "$(id -g)" "$2"
}
chown() {
  [ "$#" = 2 ] && [ "$1" = aiops41:aiops41 ] && [ "$2" = "$B/schema" ] || return 1
  printf 'owner\n' >> "$CALLS"
  command chown "$(id -u):$(id -g)" "$2"
}
step_failed() { exit 1; }
"""
    result = subprocess.run(
        ["bash", "-eu"],
        input=f"umask {mask}\nB={shlex.quote(str(backup))}\nCALLS={shlex.quote(str(calls))}\n"
        + shell
        + parent_block
        + schema_block,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert backup.stat().st_mode & 0o777 == 0o710
    assert backup.stat().st_uid == os.getuid()
    assert (backup / "schema").stat().st_mode & 0o777 == 0o700
    assert (backup / "schema").stat().st_uid == os.getuid()
    assert calls.read_text().splitlines() == ["group", "owner"]
    assert ancestor.stat().st_mode & 0o777 == 0o700
    assert (backup / "refs").stat().st_mode & 0o777 == 0o777 & ~int(mask, 8)


# --------------------------------------------------------------------------
# Stage 4：在飞任务排空门（--force-drain / --rollback-to）与受控 OCI 切换模式
# --------------------------------------------------------------------------

VALID_OCI_IMAGE = (
    "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway"
    "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)


def _render_deploy_dry_run(*args: str, extra_env: dict[str, str] | None = None) -> tuple[int, str, str, str]:
    """用 dev-host 替身运行 `deploy-41.sh --dry-run`，返回 (rc, stdout, stderr, remote_block)。"""
    stub_dir = DEV_HOST_STUB_DIR
    env = {
        **os.environ,
        "PATH": f"{stub_dir}:/home/claude/miniconda3/bin:{os.environ.get('PATH', '')}",
        "DEV_HOST_REGISTRY": str(stub_dir / "hosts.toml"),
    }
    # 隔离调用方可能残留的排空环境变量，避免宿主机环境污染断言。
    env.pop("FORCE_DRAIN", None)
    env.pop("DRAIN_TIMEOUT_SEC", None)
    if extra_env:
        env.update(extra_env)
    result = _run_bounded(
        ["bash", str(DEPLOY_DIR / "deploy-41.sh"), *args, "--dry-run"],
        cwd=REPO_ROOT,
        timeout=300,
        env=env,
    )
    stdout = result.stdout.decode("utf-8", errors="replace")
    stderr = result.stderr.decode("utf-8", errors="replace")
    block = ""
    if result.returncode == 0:
        lines = stdout.split("\n")
        start = next(i for i, line in enumerate(lines) if line.startswith("dev-host exec"))
        end = next(i for i, line in enumerate(lines) if "dry run 结束" in line)
        block = "\n".join(lines[start + 1 : end])
    return result.returncode, stdout, stderr, block


def _assert_bash_parses(script_text: str) -> None:
    checked = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", "-n", "/dev/stdin"], input=script_text, capture_output=True, text=True, check=False
    )
    assert checked.returncode == 0, f"生成的远端块语法错误：{checked.stderr}"


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub）",
)
def test_standard_commit_dry_run_includes_in_flight_drain_guard_and_parses() -> None:
    """默认 `--commit` 必须在替换源码与重启服务前注入只读在飞排空门，且远端块通过 `bash -n`。"""
    rc, stdout, stderr, block = _render_deploy_dry_run("--commit", "HEAD")
    assert rc == 0, f"dry-run 失败：\n{stdout}\n{stderr}"
    _assert_bash_parses(block)

    assert "runuser -u aiops41 -- /opt/aiops-41/.venv/bin/python - 45 <<'PYDRAIN'" in block
    assert "?mode=ro" in block
    assert "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')" in block
    assert "SELECT COUNT(*) FROM async_jobs WHERE status IN ('queued', 'running')" in block
    assert "in-flight-drain=refused" in block
    assert block.index("PYDRAIN") < block.index("rsync -a --delete /tmp/sync-check/aiops_diagnostics/")
    assert block.index("PYDRAIN") < block.index("systemctl restart aiops-gateway-41.service")

    rc2, stdout2, stderr2, block2 = _render_deploy_dry_run(
        "--commit", "HEAD", extra_env={"DRAIN_TIMEOUT_SEC": "12"}
    )
    assert rc2 == 0, f"自定义 DRAIN_TIMEOUT_SEC 失败：\n{stdout2}\n{stderr2}"
    _assert_bash_parses(block2)
    assert "runuser -u aiops41 -- /opt/aiops-41/.venv/bin/python - 12 <<'PYDRAIN'" in block2


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub）",
)
@pytest.mark.parametrize(
    ("cli_args", "extra_env", "expected_reason"),
    [
        (["--commit", "HEAD", "--force-drain"], {}, "force-drain"),
        (["--commit", "HEAD"], {"FORCE_DRAIN": "1"}, "force-drain"),
        (["--rollback-to", "HEAD"], {}, "rollback-to"),
    ],
)
def test_force_drain_and_rollback_skip_in_flight_drain_guard(
    cli_args: list[str], extra_env: dict[str, str], expected_reason: str
) -> None:
    """`--force-drain`、`FORCE_DRAIN=1` 与 `--rollback-to` 均跳过排空等待，远端块仍通过 `bash -n`。"""
    rc, stdout, stderr, block = _render_deploy_dry_run(*cli_args, extra_env=extra_env)
    assert rc == 0, f"dry-run 失败：\n{stdout}\n{stderr}"
    _assert_bash_parses(block)

    assert "PYDRAIN" not in block
    assert "in-flight-drain=refused" not in block
    assert f"in-flight-drain=skipped reason={expected_reason}" in block


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub）",
)
def test_in_flight_drain_guard_executes_against_real_gateway_schema(tmp_path: Path) -> None:
    """用真实 Gateway 表验证排空、拒绝和可读空库放行。"""
    import sqlite3
    import threading
    import time
    from contextlib import closing

    from aiops_diagnostics.gateway import gateway_schema

    def _extract_drain_block(timeout_sec: int) -> str:
        rc, stdout, stderr, block = _render_deploy_dry_run(
            "--commit", "HEAD", extra_env={"DRAIN_TIMEOUT_SEC": str(timeout_sec)}
        )
        assert rc == 0, f"dry-run 失败：\n{stdout}\n{stderr}"
        start = block.index("# 重启前在飞任务排空检查")
        end = block.index("rsync -a --delete /tmp/sync-check/aiops_diagnostics/", start)
        snippet = block[start:end]
        snippet = snippet.replace(
            "runuser -u aiops41 -- /opt/aiops-41/.venv/bin/python",
            shlex.quote(sys.executable),
        )
        return snippet

    def _run_drain(
        snippet: str, *, env_file: Path, cleanup_target: Path, marker: Path
    ) -> subprocess.CompletedProcess[str]:
        tar_path = cleanup_target.parent / "fake.tar.gz"
        tar_path.write_text("tar", encoding="utf-8")
        cleanup_target.mkdir(parents=True, exist_ok=True)
        patched = re.sub(
            r"rm -rf /tmp/sync-check /tmp/aiops-sync-[0-9a-f]+\.tar\.gz",
            f"rm -rf {shlex.quote(str(cleanup_target))} {shlex.quote(str(tar_path))}",
            snippet,
        )
        env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("AIOPS_")},
            "AIOPS_GATEWAY_ENV_FILE": str(env_file),
            "AIOPS_DRAIN_POLL_INTERVAL": "0.05",
        }
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["bash", "-eu"],
            input=f"mutate_rc=0\n{patched}\ntouch {shlex.quote(str(marker))}\n",
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def _insert_agent_run(db: Path, run_id: str, state: str) -> None:
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                """
                INSERT INTO agent_runs (
                    run_id, scope_fingerprint, scope_json, order_no, operation,
                    environment, app_id, agent_id, expected_node_id, state,
                    gateway_version, created_at, expires_at
                ) VALUES (?, 'fp', '{}', 'ORD-1', 'diag', '41', 'app1', 'agent1',
                          'node1', ?, '1.0.0', '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
                """,
                (run_id, state),
            )
            conn.commit()

    def _insert_async_job(db: Path, diag_id: str, status: str) -> None:
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                """
                INSERT INTO async_jobs (
                    diagnosis_id, scope_fingerprint, order_no, question, status,
                    created_at, updated_at, deadline_at
                ) VALUES (?, 'fp', 'ORD-1', 'q', ?, '2026-11-29T00:00:00Z',
                          '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
                """,
                (diag_id, status),
            )
            conn.commit()

    drain_zero = _extract_drain_block(0)

    # 1) 真实 schema，仅终态记录 -> 立即放行且以只读模式打开（不额外生成 WAL/SHM）
    db_idle = tmp_path / "idle" / "gateway.db"
    gateway_schema.ensure(db_idle)
    _insert_agent_run(db_idle, "run-done", "completed")
    _insert_async_job(db_idle, "diag-done", "completed")
    env_idle = tmp_path / "idle.env"
    env_idle.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_idle}\n", encoding="utf-8")
    marker_idle = tmp_path / "idle-mutated"
    res_idle = _run_drain(
        drain_zero, env_file=env_idle, cleanup_target=tmp_path / "sync-idle", marker=marker_idle
    )
    assert res_idle.returncode == 0, res_idle.stdout + res_idle.stderr
    assert "in-flight-drain=passed" in res_idle.stdout
    assert marker_idle.exists()

    # 2) 活跃 agent_runs（state='running'）超时 -> 拒绝，清理临时目录，绝不触碰生产
    db_run = tmp_path / "active-run" / "gateway.db"
    gateway_schema.ensure(db_run)
    _insert_agent_run(db_run, "run-live", "running")
    env_run = tmp_path / "run.env"
    env_run.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_run}\n", encoding="utf-8")
    sync_run = tmp_path / "sync-run"
    marker_run = tmp_path / "run-mutated"
    res_run = _run_drain(drain_zero, env_file=env_run, cleanup_target=sync_run, marker=marker_run)
    assert res_run.returncode == 1, res_run.stdout + res_run.stderr
    assert "in-flight-drain=refused" in res_run.stdout
    assert "agent_runs=1" in res_run.stdout
    assert not marker_run.exists(), "排空拒绝后不应继续替换源码或重启服务"
    assert not sync_run.exists(), "排空拒绝后应清理临时同步目录"

    # 3) 活跃 async_jobs（status='queued'）超时 -> 拒绝
    db_job = tmp_path / "active-job" / "gateway.db"
    gateway_schema.ensure(db_job)
    _insert_async_job(db_job, "diag-live", "queued")
    env_job = tmp_path / "job.env"
    env_job.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_job}\n", encoding="utf-8")
    marker_job = tmp_path / "job-mutated"
    res_job = _run_drain(
        drain_zero, env_file=env_job, cleanup_target=tmp_path / "sync-job", marker=marker_job
    )
    assert res_job.returncode == 1, res_job.stdout + res_job.stderr
    assert "in-flight-drain=refused" in res_job.stdout
    assert "async_jobs=1" in res_job.stdout
    assert not marker_job.exists()

    # 3b) 活跃 assistant_questions（status='running'）超时 -> 拒绝（防 QA_INTERRUPTED_BY_RESTART）
    db_qa = tmp_path / "active-qa" / "gateway.db"
    gateway_schema.ensure(db_qa)
    with closing(sqlite3.connect(db_qa)) as conn:
        conn.execute(
            """
            INSERT INTO assistant_questions (
                qa_id, scope_fingerprint, question, status,
                created_at, updated_at, deadline_at
            ) VALUES ('qa-live', 'fp', 'q', 'running',
                      '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
            """
        )
        conn.commit()
    env_qa = tmp_path / "qa.env"
    env_qa.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_qa}\n", encoding="utf-8")
    marker_qa = tmp_path / "qa-mutated"
    res_qa = _run_drain(drain_zero, env_file=env_qa, cleanup_target=tmp_path / "sync-qa", marker=marker_qa)
    assert res_qa.returncode == 1, res_qa.stdout + res_qa.stderr
    assert "in-flight-drain=refused" in res_qa.stdout
    assert "assistant_questions=1" in res_qa.stdout
    assert not marker_qa.exists()

    # 3c) 活跃 health_report_jobs（status='queued'）超时 -> 拒绝
    db_hr = tmp_path / "active-hr" / "gateway.db"
    gateway_schema.ensure(db_hr)
    with closing(sqlite3.connect(db_hr)) as conn:
        conn.execute(
            """
            INSERT INTO health_report_jobs (
                job_id, scope_fingerprint, order_no, rule_version, status,
                created_at, updated_at, deadline_at
            ) VALUES ('hr-live', 'fp', 'ORD-1', 'v1', 'queued',
                      '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
            """
        )
        conn.commit()
    env_hr = tmp_path / "hr.env"
    env_hr.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_hr}\n", encoding="utf-8")
    marker_hr = tmp_path / "hr-mutated"
    res_hr = _run_drain(drain_zero, env_file=env_hr, cleanup_target=tmp_path / "sync-hr", marker=marker_hr)
    assert res_hr.returncode == 1, res_hr.stdout + res_hr.stderr
    assert "in-flight-drain=refused" in res_hr.stdout
    assert "health_report_jobs=1" in res_hr.stdout
    assert not marker_hr.exists()

    # 4) 轮询窗口内在飞任务收敛为终态 -> 排空成功并放行
    drain_wait = _extract_drain_block(3)
    db_conv = tmp_path / "converge" / "gateway.db"
    gateway_schema.ensure(db_conv)
    _insert_agent_run(db_conv, "run-draining", "issued")
    env_conv = tmp_path / "conv.env"
    env_conv.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_conv}\n", encoding="utf-8")
    marker_conv = tmp_path / "conv-mutated"

    def _finish_soon() -> None:
        time.sleep(0.15)
        with closing(sqlite3.connect(db_conv)) as conn:
            conn.execute("UPDATE agent_runs SET state = 'completed' WHERE run_id = 'run-draining'")
            conn.commit()

    worker = threading.Thread(target=_finish_soon, daemon=True)
    worker.start()
    res_conv = _run_drain(
        drain_wait, env_file=env_conv, cleanup_target=tmp_path / "sync-conv", marker=marker_conv
    )
    worker.join(timeout=5)
    assert res_conv.returncode == 0, res_conv.stdout + res_conv.stderr
    assert "in-flight-drain=passed" in res_conv.stdout
    assert marker_conv.exists()

    # 锁须跨过 SQLite 首次 3 秒等待，才能覆盖重试，而不只是在首次连接内等到解锁。
    db_lock = tmp_path / "locked.db"
    gateway_schema.ensure(db_lock)
    env_lock = tmp_path / "locked.env"
    env_lock.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_lock}\n", encoding="utf-8")
    marker_lock = tmp_path / "locked-mutated"
    lock_ready = threading.Event()

    def _unlock_soon() -> None:
        with closing(sqlite3.connect(db_lock)) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("BEGIN EXCLUSIVE")
            lock_ready.set()
            time.sleep(4)
            conn.rollback()

    drain_for_lock = _extract_drain_block(9)
    lock_worker = threading.Thread(target=_unlock_soon, daemon=True)
    lock_worker.start()
    assert lock_ready.wait(timeout=5)
    res_lock = _run_drain(
        drain_for_lock, env_file=env_lock, cleanup_target=tmp_path / "sync-lock", marker=marker_lock
    )
    lock_worker.join(timeout=5)
    assert res_lock.returncode == 0, res_lock.stdout + res_lock.stderr
    assert "in-flight-drain=passed" in res_lock.stdout
    assert marker_lock.exists()

    # 5) 缺失或损坏的库不能证明已排空；只有可读但缺表的空库可放行。
    env_missing = tmp_path / "missing.env"
    env_missing.write_text(
        f"AIOPS_GATEWAY_DATABASE_FILE={tmp_path / 'does-not-exist.db'}\n", encoding="utf-8"
    )
    marker_missing = tmp_path / "missing-mutated"
    res_missing = _run_drain(
        drain_zero, env_file=env_missing, cleanup_target=tmp_path / "sync-missing", marker=marker_missing
    )
    assert res_missing.returncode == 1, res_missing.stdout + res_missing.stderr
    assert "in-flight-drain=error reason=db-missing" in res_missing.stdout
    assert "in-flight-drain=refused" in res_missing.stdout
    assert "in-flight-drain=passed" not in res_missing.stdout
    assert not marker_missing.exists()

    db_corrupt = tmp_path / "corrupt.db"
    db_corrupt.write_bytes(b"not a SQLite database")
    env_corrupt = tmp_path / "corrupt.env"
    env_corrupt.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_corrupt}\n", encoding="utf-8")
    marker_corrupt = tmp_path / "corrupt-mutated"
    res_corrupt = _run_drain(
        drain_zero, env_file=env_corrupt, cleanup_target=tmp_path / "sync-corrupt", marker=marker_corrupt
    )
    assert res_corrupt.returncode == 1, res_corrupt.stdout + res_corrupt.stderr
    assert "in-flight-drain=error reason=db-query-failed" in res_corrupt.stdout
    assert "in-flight-drain=refused" in res_corrupt.stdout
    assert "in-flight-drain=passed" not in res_corrupt.stdout
    assert not marker_corrupt.exists()

    db_empty = tmp_path / "empty.db"
    with closing(sqlite3.connect(db_empty)) as conn:
        conn.execute("CREATE TABLE unrelated (id INTEGER)")
        conn.commit()
    env_empty = tmp_path / "empty.env"
    env_empty.write_text(f"AIOPS_GATEWAY_DATABASE_FILE={db_empty}\n", encoding="utf-8")
    marker_empty = tmp_path / "empty-mutated"
    res_empty = _run_drain(
        drain_zero, env_file=env_empty, cleanup_target=tmp_path / "sync-empty", marker=marker_empty
    )
    assert res_empty.returncode == 0, res_empty.stdout + res_empty.stderr
    assert "missing=agent_runs,async_jobs,assistant_questions,health_report_jobs" in res_empty.stdout
    assert not Path(f"{db_empty}-wal").exists()
    assert not Path(f"{db_empty}-shm").exists()
    assert marker_empty.exists()


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway:latest",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway:v1.0.0@sha256:{'a' * 64}",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:0123456789abcdef",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:{'A' * 64}",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:{'a' * 64};id",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/$(id)/aiops-gateway@sha256:{'a' * 64}",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:{'a' * 64} --evil",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:{'a' * 64}\nid",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/../aiops-gateway@sha256:{'a' * 64}",
        f"aiops-gateway@sha256:{'a' * 64}",
    ],
)
def test_oci_image_rejects_invalid_and_injection_references(bad_ref: str) -> None:
    """`--oci-image` 必须拒绝 `:latest`、缺 `@sha256`、大小写/长度非法以及空白/shell 元字符注入。"""
    result = _run(DEPLOY_DIR / "deploy-41.sh", "--commit", "HEAD", "--oci-image", bad_ref, "--dry-run")
    assert result.returncode != 0, f"非法镜像引用未被拒绝：{bad_ref!r}\n{result.stdout}"
    assert "非法的 --oci-image" in result.stderr


def test_oci_image_requires_commit_or_rollback_and_validates_drain_env() -> None:
    """`--oci-image` 只能配合 `--commit` 或 `--rollback-to`，且排空环境变量必须合法。"""
    only_oci = _run(DEPLOY_DIR / "deploy-41.sh", "--oci-image", VALID_OCI_IMAGE, "--dry-run")
    assert only_oci.returncode != 0
    assert "必须给 --commit" in only_oci.stderr

    bad_timeout = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", str(DEPLOY_DIR / "deploy-41.sh"), "--commit", "HEAD", "--dry-run"],
        env={**os.environ, "DRAIN_TIMEOUT_SEC": "not-a-number"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_timeout.returncode != 0
    assert "DRAIN_TIMEOUT_SEC" in bad_timeout.stderr

    bad_force = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", str(DEPLOY_DIR / "deploy-41.sh"), "--commit", "HEAD", "--dry-run"],
        env={**os.environ, "FORCE_DRAIN": "yes"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_force.returncode != 0
    assert "FORCE_DRAIN" in bad_force.stderr


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub）",
)
def test_oci_image_dry_run_renders_valid_remote_block_without_tarball() -> None:
    """合法 `--oci-image` 渲染独立 OCI 远端块：不上传 tarball、过 `bash -n`、含排空与回滚。"""
    rc, stdout, stderr, block = _render_deploy_dry_run("--commit", "HEAD", "--oci-image", VALID_OCI_IMAGE)
    assert rc == 0, f"OCI dry-run 失败：\n{stdout}\n{stderr}"
    _assert_bash_parses(block)

    assert "dev-host cp " not in stdout, "OCI 模式不应上传 src/ tarball"
    assert f"OCI_IMAGE={VALID_OCI_IMAGE}" in stdout
    assert "container.env" in stdout
    assert "container.env.bak" in stdout

    assert f"OCI_IMAGE='{VALID_OCI_IMAGE}'" in block
    assert "docker pull" in block
    assert "oci-version-check=passed" in block
    assert "oci-runtime-deps=passed" in block
    assert "oci-runtime-deps=refused" in block
    assert "CONTAINER_PASSWD=/etc/aiops-41/container.passwd" in block
    assert "container.passwd.bak" in block
    assert ":/etc/passwd:ro" in block
    assert '"-G", "127.0.0.1"' in block
    for ssh_bin in ("ssh", "scp", "ssh-keygen", "ssh-keyscan"):
        assert f'"{ssh_bin}"' in block
    assert "PYDRAIN" in block
    assert "in-flight-drain=refused" in block
    assert "container.env.bak" in block
    assert block.count("health_version()") == 1
    assert "mutate_rc" in block
    assert "rollback=restored" in block
    assert "rollback=also-failed" in block

    # 带端口号的私有仓库同样接受并渲染合法远端块
    with_port = f"registry.internal:5000/release/aiops-gateway@sha256:{'f' * 64}"
    rc_port, stdout_port, stderr_port, block_port = _render_deploy_dry_run(
        "--commit", "HEAD", "--oci-image", with_port
    )
    assert rc_port == 0, f"带端口 OCI dry-run 失败：\n{stdout_port}\n{stderr_port}"
    _assert_bash_parses(block_port)
    assert f"OCI_IMAGE='{with_port}'" in block_port

    # OCI 模式 + --force-drain 与 --rollback-to 均跳过排空且通过 bash -n
    for extra_args, reason in (
        (["--commit", "HEAD", "--oci-image", VALID_OCI_IMAGE, "--force-drain"], "force-drain"),
        (["--rollback-to", "HEAD", "--oci-image", VALID_OCI_IMAGE], "rollback-to"),
    ):
        rc2, stdout2, stderr2, block2 = _render_deploy_dry_run(*extra_args)
        assert rc2 == 0, f"OCI {extra_args} 失败：\n{stdout2}\n{stderr2}"
        _assert_bash_parses(block2)
        assert "PYDRAIN" not in block2
        assert f"in-flight-drain=skipped reason={reason}" in block2


@pytest.mark.skipif(
    not (DEV_HOST_STUB_DIR / "dev-host").is_file(),
    reason="dev-host 替身缺失（tests/fixtures/dev-host-stub）",
)
def test_oci_container_env_writer_atomically_updates_image_ref(tmp_path: Path) -> None:
    """从 OCI 渲染块抽取真实 `PYCTR` 脚本执行，验证原子更新 `IMAGE_REF` 且保留既有键。"""
    rc, stdout, stderr, block = _render_deploy_dry_run("--commit", "HEAD", "--oci-image", VALID_OCI_IMAGE)
    assert rc == 0, f"OCI dry-run 失败：\n{stdout}\n{stderr}"
    match = re.search(r"<<'PYCTR'.*?\n(.*?)\nPYCTR\n", block, re.DOTALL)
    assert match is not None, "OCI 远端块缺少 PYCTR heredoc"
    pyctr = match.group(1)

    env_path = tmp_path / "container.env"
    env_path.write_text(
        "ENV_NAME=41\nIMAGE_REF=old-registry/repo@sha256:old\nCUSTOM_FLAG=keep-me\nLOCAL_PORT=8788\n",
        encoding="utf-8",
    )
    run = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-", str(env_path), VALID_OCI_IMAGE, "1001", "1001"],
        input=pyctr,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    lines = env_path.read_text(encoding="utf-8").splitlines()
    assert f"IMAGE_REF={VALID_OCI_IMAGE}" in lines
    assert "CUSTOM_FLAG=keep-me" in lines
    assert "RUN_UID=1001" in lines
    assert "RUN_GID=1001" in lines
    assert sum(1 for line in lines if line.startswith("IMAGE_REF=")) == 1
    assert not (tmp_path / ".container.env.next").exists()
    assert env_path.stat().st_mode & 0o777 == 0o644
