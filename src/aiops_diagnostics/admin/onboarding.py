"""环境目录、草稿、计划、任务派发与正式发布运维命令。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer

from aiops_diagnostics.admin import common
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings


def environment_registry_command(
    action: Annotated[str, typer.Argument(help="check（摘要）、apply（发布）、migrate（升级管理目录）")],
    registry: Annotated[Path, typer.Option("--registry", help="独立私有目录内的登记JSON")],
    file: Annotated[Path | None, typer.Option("--file", help="环境数组JSON（0600）")] = None,
    expected_revision: Annotated[int, typer.Option("--expected-revision", help="预期版本，首次为0")] = 0,
    actor: Annotated[str, typer.Option("--by", help="审计操作人")] = "aiops-admin",
) -> None:
    """维护平台环境与租户登记；输出版本/数量，不打印地址或配置引用。"""
    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding import registry as environment_registry

    try:
        if action == "apply":
            if file is None:
                raise ValueError("apply需要--file")
            validate_private_file(file)
            if file.stat().st_size > environment_registry.MAX_BYTES:
                raise ValueError("输入过大")
            incoming = json.loads(file.read_text(), object_pairs_hook=environment_registry._unique_object)
            managers = None
            if isinstance(incoming, dict):
                if set(incoming) != {"environments", "managers"}:
                    raise ValueError("新版输入须含environments和managers")
                managers, incoming = incoming["managers"], incoming["environments"]
                if managers is None:
                    raise ValueError("managers须为数组")
            environment_registry.apply(
                registry, incoming, expected_revision=expected_revision, actor=actor, managers=managers
            )
        elif action == "migrate":
            environment_registry.migrate(registry, expected_revision=expected_revision, actor=actor)
        elif action != "check":
            raise ValueError("action只能是check、apply或migrate")
        body = environment_registry.load(registry)
    except (OSError, ValueError, RuntimeError) as exc:
        typer.echo(
            json.dumps(
                {
                    "error": "ENVIRONMENT_REGISTRY_REFUSED",
                    "reason": str(exc)
                    if isinstance(exc, environment_registry.RegistryError)
                    else "ENVIRONMENT_REGISTRY_IO_FAILED"
                    if isinstance(exc, OSError)
                    else "INVALID_INPUT",
                }
            )
        )
        raise typer.Exit(1) from exc
    typer.echo(
        json.dumps(
            {
                "revision": body["revision"],
                "environments": len(body["environments"]),
                "tenants": sum(len(r["tenants"]) for r in body["environments"]),
            }
        )
    )


def environment_adopt_execution_command(
    database: Annotated[Path, typer.Option("--database", help="Gateway SQLite 数据库路径（0600）")],
    source: Annotated[str, typer.Option("--from", help="源执行环境编号（如 production-41）")],
    target: Annotated[str, typer.Option("--to", help="目标执行环境编号（如 41）")],
    backup: Annotated[
        Path | None, typer.Option("--backup", help="独占私有备份清单路径；省略则为只读预演")
    ] = None,
    restore: Annotated[bool, typer.Option("--restore", help="按本次备份清单执行逐项 CAS 恢复")] = False,
    actor: Annotated[str, typer.Option("--by", help="审计操作人")] = "aiops-admin",
    config_ref: Annotated[
        list[Path] | None, typer.Option("--config-ref", help="可选只读检查的环境配置文件路径（可重复）")
    ] = None,
    verify_bindings: Annotated[
        bool, typer.Option("--verify-bindings", help="迁移/恢复前用真实运行时加载器核验全部活跃路由")
    ] = False,
    bindings_file: Annotated[
        Path | None,
        typer.Option("--bindings-file", help="可选静态路由绑定文件，配合 --verify-bindings 核对无重名冲突"),
    ] = None,
) -> None:
    """一次性受控执行环境迁移：默认只读预演，带 --backup 执行单事务迁移或 --restore CAS 恢复。"""
    from aiops_diagnostics.onboarding import execution_adoption as adoption

    try:
        result = adoption.adopt(
            database,
            source,
            target,
            actor=actor,
            backup=backup,
            restore=restore,
            config_files=tuple(config_ref or ()),
            verify_bindings=verify_bindings,
            bindings_file=bindings_file,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        typer.echo(
            json.dumps(
                {
                    "error": "ENVIRONMENT_ADOPTION_REFUSED",
                    "reason": str(exc)
                    if isinstance(exc, adoption.AdoptionError)
                    else "ADOPTION_IO_FAILED"
                    if isinstance(exc, OSError)
                    else "INVALID_INPUT",
                }
            )
        )
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_draft_command(
    registry: Annotated[Path, typer.Option("--registry", help="私有生效目录JSON")],
    file: Annotated[
        Path, typer.Option("--file", help="含identity/draft/revision/registry_revision的私有JSON")
    ],
) -> None:
    """受管恢复入口；与管理API共用草稿校验、显式授权和版本比较，不激活环境。"""
    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding import drafts as environment_drafts
    from aiops_diagnostics.onboarding import registry as directory

    try:
        validate_private_file(file)
        if file.stat().st_size > 65536:
            raise ValueError("input too large")
        data = json.loads(file.read_text(), object_pairs_hook=directory._unique_object)
        if not isinstance(data, dict) or set(data) != {"identity", "draft", "revision", "registry_revision"}:
            raise ValueError("invalid input")
        identity = data["identity"]
        if (
            not isinstance(identity, list)
            or len(identity) != 3
            or any(not isinstance(v, str) for v in identity)
        ):
            raise ValueError("invalid identity")
        result = environment_drafts.save(
            registry,
            tuple(identity),
            data["draft"],
            expected_revision=data["revision"],
            registry_revision=data["registry_revision"],
        )
    except (OSError, ValueError, RuntimeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_DRAFT_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result))


def environment_plan_command(
    registry: Annotated[Path, typer.Option("--registry", help="私有生效目录")],
    file: Annotated[Path, typer.Option("--file", help="含identity和计划请求的私有JSON")],
    references: Annotated[Path | None, typer.Option("--references", help="受控部署引用清单")] = None,
    output: Annotated[
        Path | None, typer.Option("--output", help="仅编号回读时导出私有停用候选包；不安装")
    ] = None,
) -> None:
    """与管理API共用配置摘要预检或计划回读；不安装、不激活。"""
    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding import plans as environment_plans
    from aiops_diagnostics.onboarding import registry as environment_registry

    try:
        validate_private_file(file)
        if file.stat().st_size > 65536:
            raise ValueError("input too large")
        data = json.loads(file.read_text(), object_pairs_hook=environment_registry._unique_object)
        if not isinstance(data, dict):
            raise ValueError("invalid input")
        identity = data.pop("identity", None)
        if (
            not isinstance(identity, list)
            or len(identity) != 3
            or any(not isinstance(v, str) for v in identity)
        ):
            raise ValueError("invalid identity")
        if set(data) == {"id"}:
            result = (
                environment_plans.export(registry, tuple(identity), data["id"], references, output)
                if output is not None
                else environment_plans.read(registry, tuple(identity), data["id"], references)
            )
        elif set(data) == {"environment", "revision", "registry_revision"}:
            if output is not None:
                raise ValueError("export requires a frozen plan id")
            result = environment_plans.preflight(
                registry,
                tuple(identity),
                data["environment"],
                data["revision"],
                data["registry_revision"],
                references,
            )
        else:
            raise ValueError("invalid input")
    except (OSError, ValueError, RuntimeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_PLAN_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_artifacts_command(
    context: typer.Context,
    registry: Annotated[Path, typer.Option("--registry", help="计划使用的私有生效目录")],
    references: Annotated[Path, typer.Option("--references", help="0600受控部署引用文件")],
    file: Annotated[Path, typer.Option("--file", help="0600身份、CAS摘要和制品输入JSON")],
) -> None:
    """CAS更新应用/安装器或既有配置版本；不安装或激活。"""
    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding import plans as environment_plans
    from aiops_diagnostics.onboarding import registry as environment_registry

    try:
        settings = common._settings_with_config_file(context)
        configured_registry = getattr(settings, "environment_management_registry_file", "") or getattr(
            settings, "environment_registry_file", ""
        )
        if not configured_registry or Path(configured_registry).absolute() != registry.absolute():
            raise ValueError("registry path must match the installed management registry")
        if (
            not settings.environment_onboarding_file
            or Path(settings.environment_onboarding_file).absolute() != references.absolute()
        ):
            raise ValueError("references path must match the installed onboarding reference")
        validate_private_file(file)
        if file.stat().st_size > 65536:
            raise ValueError("input too large")
        data = json.loads(file.read_text(), object_pairs_hook=environment_registry._unique_object)
        if not isinstance(data, dict) or set(data) not in (
            {"identity", "environment", "expected_sha256", "application", "installer"},
            {"identity", "environment", "expected_sha256", "configuration"},
        ):
            raise ValueError("invalid input")
        identity = data["identity"]
        if (
            not isinstance(identity, list)
            or len(identity) != 3
            or any(not isinstance(value, str) for value in identity)
        ):
            raise ValueError("invalid identity")
        result = environment_plans.update_artifact_references(
            references,
            registry_path=registry,
            identity=tuple(identity),
            environment=data["environment"],
            expected_sha256=data["expected_sha256"],
            application=data.get("application"),
            installer=data.get("installer"),
            configuration=data.get("configuration"),
        )
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_REFERENCES_UPDATE_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result))


def environment_runtime_command(
    context: typer.Context,
    file: Annotated[Path, typer.Option("--file", help="含identity、计划及双端任务编号的私有JSON")],
    node: Annotated[Path, typer.Option("--node", help="目标环境专属节点配置引用，私有JSON")],
    output: Annotated[Path, typer.Option("--output", help="全新私有运行工件；不安装或激活")],
) -> None:
    """将已观察候选资源接线为受控运行工件，秘密仅保存在工件。"""
    from aiops_diagnostics.onboarding import runtime as environment_runtime

    try:
        validate = environment_runtime._private_json(file)[0]
        settings = common._settings_with_config_file(context)
        result = environment_runtime.export(settings, validate, node, output)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_RUNTIME_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_runtime_register_command(
    context: typer.Context,
    sha256: Annotated[str, typer.Option("--sha256", help="现役运行工件的受管摘要")],
    receipt_fd: Annotated[int, typer.Option("--receipt-fd", help="仅安装器传入的只读账本描述符")],
    observe_only: Annotated[bool, typer.Option("--observe-only", help="只读核对，缺失时不补登记")] = False,
) -> None:
    """登记已安装的停用工作区与双端应用，不发布或启用。"""
    from aiops_diagnostics.onboarding.runtime import register_installed

    try:
        result = register_installed(
            common._settings_with_config_file(context), sha256, receipt_fd, observe_only=observe_only
        )
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_RUNTIME_REGISTRATION_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_task_worker(
    task_id: Annotated[str | None, typer.Option("--id", help="指定编号；省略自动领取一个待处理预检")] = None,
    gateway: Annotated[str | None, typer.Option("--gateway", help="获准中央HTTPS或本机回环入口")] = None,
    key_file: Annotated[Path | None, typer.Option("--key-file", help="独立内部HMAC密钥文件0600")] = None,
    central_target: Annotated[
        str | None, typer.Option("--central-target", help="受管中央档案；不传执行密钥")
    ] = None,
) -> None:
    """受管运维主机单次核对现场；不在业务Gateway运行，不安装或激活。"""
    import subprocess

    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.gateway.gateway_config import canonical_gateway_url

    try:
        key = ""
        if central_target:
            if gateway is not None or key_file is not None:
                raise ValueError("central transport cannot carry a key or URL")
        else:
            if gateway is None or key_file is None:
                raise ValueError("gateway and key required")
            validate_private_file(key_file)
            key = key_file.read_text().strip()
            if not key or key_file.stat().st_size > 4096:
                raise ValueError("invalid worker key")
        root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
        from aiops_diagnostics.onboarding import task_ssh_runner as worker

        result = worker.run(
            root,
            canonical_gateway_url(gateway) if gateway else "",
            key,
            task_id,
            central_target=central_target,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_TASK_WORKER_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_task_dispatch(context: typer.Context) -> None:
    """中央固定身份接收stdin任务JSON；配置/密钥不返回运维宿主。"""
    _environment_dispatch(context)


def environment_trial_dispatch(context: typer.Context) -> None:
    """受管服务身份向本机候选入口转交stdin；公司会话仅交目标。"""
    _environment_dispatch(context, trial=True)


def _environment_dispatch(context, *, trial=False):
    import http.client
    import pwd
    import socket
    import sys

    from dotenv import dotenv_values

    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding.task_ssh_runner import call

    try:
        config = context.obj.get("config_file")
        import re

        from aiops_diagnostics.onboarding.wizard_target_seed import config_root

        match = (
            re.fullmatch(r"aiops-access-([a-z0-9][a-z0-9_-]{0,31})", config.parent.name) if config else None
        )
        target_profile = bool(trial and match and config == config_root(match[1]) / "production.env")
        environment = match[1] if target_profile else "41"
        # 目标配置由既有服务身份所有，不能让调用者指定另一身份或路径。
        expected_uid = config.stat().st_uid if target_profile else pwd.getpwnam("aiops41").pw_uid
        if os.getuid() != expected_uid or (
            not target_profile and config != Path("/etc/aiops-41/gateway.env")
        ):
            raise ValueError("central service identity and fixed configuration required")
        validate_private_file(config)
        os.environ.update(
            {k: v for k, v in dotenv_values(config, interpolate=False).items() if v is not None}
        )
        if target_profile:
            os.environ.update(
                {
                    "AIOPS_GATEWAY_ENVIRONMENT": environment,
                    "AIOPS_GATEWAY_SERVER_CONFIG_FILE": str(config),
                    "AIOPS_GATEWAY_DATABASE_FILE": f"/var/lib/aiops-access-{environment}/gateway/gateway.db",
                }
            )
        settings = GatewayServerSettings.from_env()
        if settings.environment != environment:
            raise ValueError("central profile not configured")
        if not settings.environment_task_key:
            raise ValueError("ENVIRONMENT_VALIDATION_KEY_REQUIRED")
        # 目标只取本机配置；bind验证地址确实属于本机，不从stdin指定上游。
        host = settings.bind_host if settings.bind_host not in {"0.0.0.0", "::"} else "127.0.0.1"
        with socket.socket() as sock:
            sock.bind((host, 0))
        raw = sys.stdin.buffer.read(262145)
        if len(raw) > 262144:
            raise ValueError("input too large")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("invalid payload")
        max_input_bytes = (
            262144 if (not trial and payload.get("wizard_job") == "save_release_catalog") else 65536
        )
        if len(raw) > max_input_bytes:
            raise ValueError("input too large")
        port = int(os.environ.get("AIOPS_GATEWAY_PORT", "18951")) if target_profile else settings.port
        if trial:
            import time

            from aiops_diagnostics.common.http_auth import build_internal_token_headers

            # 本机Gateway可监听桥地址；管理请求来源仍须为回环，不能放宽入口门。
            connection = http.client.HTTPConnection(
                host,
                port,
                timeout=220
                if payload.get("action")
                in {"business-step", "operator-candidate-run", "publication-consumer-run"}
                else 30,
                source_address=("::1" if ":" in host else "127.0.0.1", 0),
            )
            from contextlib import closing, nullcontext

            from aiops_diagnostics.common.local_trial_dispatch import local_proof, requires_local_proof

            proof_required = getattr(settings, "database_file", None) is not None and requires_local_proof(
                payload.get("action"), capability=payload.get("capability"), payload=payload
            )
            with (
                local_proof(settings, raw) if proof_required else nullcontext(None) as proof,
                closing(connection),
            ):
                connection.request(
                    "POST",
                    "/v1/internal/environment-trial",
                    body=raw,
                    headers={
                        **({"X-AIOps-Local-Dispatch": proof} if proof else {}),
                        **build_internal_token_headers(settings.environment_task_key, 300, int(time.time())),
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                body = response.read(65537)
                if response.status != 200 or len(body) > 65536:
                    raise ValueError("local candidate trial refused")
                result = json.loads(body)
        else:
            result = call(f"http://{host}:{port}", settings.environment_task_key, payload)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        code = (
            "ENVIRONMENT_VALIDATION_KEY_REQUIRED"
            if str(exc) == "ENVIRONMENT_VALIDATION_KEY_REQUIRED"
            else "ENVIRONMENT_TASK_DISPATCH_REFUSED"
        )
        typer.echo(json.dumps({"error": code}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def environment_release_command(
    context: typer.Context,
    action: Annotated[str, typer.Argument(help="prepare/publish/observe/restore")],
    file: Annotated[Path, typer.Option("--file", help="安装器准备的私有发布工件")],
    receipt_fd: Annotated[int, typer.Option("--receipt-fd", help="root只读installed账本描述符")],
    release_fd: Annotated[int, typer.Option("--release-fd", help="root只读已批准发布工件描述符")],
) -> None:
    """仅受管安装器消费冻结内容，不访问Console管理接口。"""
    import fcntl
    import stat

    from aiops_diagnostics.common.private_files import validate_private_file
    from aiops_diagnostics.onboarding.release import context_for, operation

    settings = common._settings_with_config_file(context)
    try:
        receipt_path = Path("/opt/aiops-access-" + settings.environment + "/installed.json")
        info = os.fstat(receipt_fd)
        if (
            info.st_uid != 0
            or info.st_mode & 0o077
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or fcntl.fcntl(receipt_fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
            or receipt_path.is_symlink()
            or (info.st_dev, info.st_ino) != (receipt_path.stat().st_dev, receipt_path.stat().st_ino)
        ):
            raise ValueError("root installation receipt required")
        validate_private_file(file)
        if file.stat().st_size > 1048576 or action not in {"prepare", "publish", "observe", "restore"}:
            raise ValueError("release request refused")
        approval = os.fstat(release_fd)
        if (
            approval.st_uid != 0
            or approval.st_mode & 0o077
            or not stat.S_ISREG(approval.st_mode)
            or approval.st_nlink != 1
            or fcntl.fcntl(release_fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
        ):
            raise ValueError("root approved artifact required")
        os.lseek(release_fd, 0, os.SEEK_SET)
        approved = os.read(release_fd, 1048577)
        if len(approved) > 1048576 or file.read_bytes() != approved:
            raise ValueError("approved artifact changed")
        document = json.loads(approved)
        result = operation(context_for(settings), document, action)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        typer.echo(json.dumps({"error": "ENVIRONMENT_RELEASE_REFUSED"}))
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result))


def environment_data_preflight_command(
    config: Annotated[Path, typer.Option("--config", help="目标环境 0600 配置文件路径")],
    company_gateway_url: Annotated[
        str, typer.Option("--company-gateway-url", help="可选公司网关地址，用于自动发现租户列表")
    ] = "",
    discover_samples: Annotated[
        bool, typer.Option("--discover-samples", help="只读采样脱敏验收候选订单与离线设备")
    ] = False,
    tsdata_fallback_url: Annotated[
        list[str] | None,
        typer.Option("--tsdata-fallback-url", help="可选本机回环时序服务候选地址（可重复）"),
    ] = None,
) -> None:
    """执行目标环境数据面全量只读预检，输出零秘密的结构化体检单与白名单修复建议。"""
    from aiops_diagnostics.onboarding.data_preflight import (
        DEFAULT_TSDATA_LOOPBACK_CANDIDATES,
        run_data_preflight_from_file,
    )

    try:
        fallbacks = tuple(tsdata_fallback_url) if tsdata_fallback_url else DEFAULT_TSDATA_LOOPBACK_CANDIDATES
        report = run_data_preflight_from_file(
            config,
            company_gateway_url=company_gateway_url,
            tsdata_fallback_urls=fallbacks,
            discover_samples=discover_samples,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        typer.echo(
            json.dumps(
                {
                    "error": "ENVIRONMENT_DATA_PREFLIGHT_REFUSED",
                    "reason": type(exc).__name__,
                }
            )
        )
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(report, ensure_ascii=False))
    if not report.get("ready"):
        raise typer.Exit(1)


def environment_app_bundle_command(
    etc_root: Annotated[
        Path, typer.Option("--etc-root", help="配置根目录（默认 /etc，供单测隔离覆写）")
    ] = Path("/etc"),
    var_root: Annotated[
        Path, typer.Option("--var-root", help="运行数据根目录（默认 /var/lib，供单测隔离覆写）")
    ] = Path("/var/lib"),
) -> None:
    """容器内标准 Store 跨环境受管应用执行入口：从 stdin 读取有界 JSON bundle 并输出结构化结果。"""
    import sys

    from aiops_diagnostics.onboarding import app_bundle

    try:
        max_bytes = app_bundle.MAX_BUNDLE_BYTES
        stdin_buffer = getattr(sys.stdin, "buffer", None)
        if stdin_buffer is not None:
            raw_bytes = stdin_buffer.read(max_bytes + 1)
            if len(raw_bytes) > max_bytes:
                raise app_bundle.AppBundleError("BUNDLE_TOO_LARGE")
            raw_text = raw_bytes.decode("utf-8")
        else:
            raw_text = sys.stdin.read(max_bytes + 1)
            if len(raw_text.encode("utf-8")) > max_bytes:
                raise app_bundle.AppBundleError("BUNDLE_TOO_LARGE")
        bundle = json.loads(raw_text)
        result = app_bundle.execute_app_bundle(bundle, etc_root=etc_root, var_root=var_root)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        code = str(exc) if isinstance(exc, app_bundle.AppBundleError) else "ENVIRONMENT_APP_BUNDLE_REFUSED"
        typer.echo(json.dumps({"ok": False, "error": code}, ensure_ascii=False), err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, ensure_ascii=False))


def register(app: typer.Typer) -> None:
    app.command("environment-registry")(environment_registry_command)
    app.command("environment-adopt-execution")(environment_adopt_execution_command)
    app.command("environment-draft")(environment_draft_command)
    app.command("environment-plan")(environment_plan_command)
    app.command("environment-artifacts")(environment_artifacts_command)
    app.command("environment-runtime")(environment_runtime_command)
    app.command("environment-runtime-register")(environment_runtime_register_command)
    app.command("environment-task-worker")(environment_task_worker)
    app.command("environment-task-dispatch")(environment_task_dispatch)
    app.command("environment-trial-dispatch")(environment_trial_dispatch)
    app.command("environment-release")(environment_release_command)
    app.command("environment-data-preflight")(environment_data_preflight_command)
    app.command("environment-app-bundle")(environment_app_bundle_command)
