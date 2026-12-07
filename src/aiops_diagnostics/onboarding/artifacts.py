"""P3应用包与安装器的只读成员校验；不执行归档代码、不证明Git合并来源。"""

import ast
import hashlib
import io
import json
import re
import tarfile
import threading
import zipfile
import zlib
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any

_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 64
_MANIFEST_CACHE: OrderedDict[tuple[str, str], dict] = OrderedDict()
_OPERATOR_PROTOCOL_CACHE: OrderedDict[tuple[str, str], dict] = OrderedDict()
_INSTALLER_CACHE: OrderedDict[str, str] = OrderedDict()


def _cache_get(cache: OrderedDict, key):
    with _CACHE_LOCK:
        value = cache.get(key)
        if value is not None:
            cache.move_to_end(key)
        return value


def _cache_put(cache: OrderedDict, key, value) -> None:
    with _CACHE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _CACHE_MAX:
            cache.popitem(last=False)


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("regular file required")
    return path


def _manifest_from_verified_stream(stream, digest, python_minor):
    cache_key = (digest, python_minor)
    cached = _cache_get(_MANIFEST_CACHE, cache_key)
    if cached is not None:
        return dict(cached)
    stream.seek(0)
    with tarfile.open(fileobj=stream) as bundle:
        members = bundle.getmembers()
        if len(members) > 101 or sum(m.size for m in members) > 512 * 1024 * 1024:
            raise ValueError("artifact too large")
        files = {}
        for member in members:
            name = PurePosixPath(member.name)
            if (
                name.is_absolute()
                or ".." in name.parts
                or str(name) != member.name
                or member.issym()
                or member.islnk()
                or not (member.isdir() or member.isfile())
                or (member.isdir() and member.name != "wheelhouse")
            ):
                raise ValueError("unsafe archive member")
            if member.isfile():
                if member.name in files or member.size > 128 * 1024 * 1024:
                    raise ValueError("duplicate or oversized member")
                if member.name not in {"manifest.json", "SHA256SUMS"} and not (
                    name.parent == PurePosixPath("wheelhouse") and name.suffix == ".whl"
                ):
                    raise ValueError("unexpected artifact member")
                files[member.name] = member
        if not {"manifest.json", "SHA256SUMS"} <= files.keys() or len(files) > 100:
            raise ValueError("artifact file set invalid")
        checks = {}
        for line in bundle.extractfile(files["SHA256SUMS"]).read().decode().splitlines():
            sha, name = line.split("  ", 1)
            if not re.fullmatch(r"[a-f0-9]{64}", sha) or name in checks:
                raise ValueError("invalid digest manifest")
            checks[name] = sha
        if set(checks) != set(files) - {"SHA256SUMS"}:
            raise ValueError("artifact file set mismatch")
        for name, sha in checks.items():
            with bundle.extractfile(files[name]) as member_stream:
                if hashlib.file_digest(member_stream, "sha256").hexdigest() != sha:
                    raise ValueError("artifact member mismatch")
        body = json.load(bundle.extractfile(files["manifest.json"]))
        if (
            not isinstance(body, dict)
            or set(body) != {"schema", "revision", "python", "platform", "version"}
            or type(body["schema"]) is not int
            or body["schema"] != 1
            or not all(isinstance(body[k], str) for k in ("revision", "python", "platform", "version"))
            or body["python"] != python_minor
            or body["platform"] != "linux-x86_64"
            or not re.fullmatch(r"[a-f0-9]{40}", body["revision"])
            or not re.fullmatch(r"\d+\.\d+\.\d+\+" + body["revision"][:12], body["version"])
            or sum(name.startswith("wheelhouse/aiops_diagnostics-") for name in files) != 1
        ):
            raise ValueError("incompatible artifact")
        _cache_put(_MANIFEST_CACHE, cache_key, dict(body))
        return dict(body)


@contextmanager
def _verified_application(archive, digest, python_minor):
    regular(archive)
    if archive.stat().st_size > 512 * 1024 * 1024:
        raise ValueError("archive too large")
    if (
        not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or not isinstance(python_minor, str)
    ):
        raise ValueError("archive digest mismatch")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("archive digest mismatch")
        yield stream


def manifest(archive, digest, python_minor):
    with _verified_application(archive, digest, python_minor) as stream:
        return _manifest_from_verified_stream(stream, digest, python_minor)


def local_operator_protocol() -> dict[str, Any]:
    from aiops_diagnostics.operator import operator_agent, operator_tools

    return {
        "schema": operator_agent.SCHEMA,
        "history_policy": operator_agent.HISTORY_POLICY,
        "instructions": operator_agent.INSTRUCTIONS,
        "sop": operator_agent.sop(),
        "tools": operator_tools.tools(),
    }


def operator_protocol_from_archive(archive: Path, digest: str, python_minor: str) -> dict[str, Any]:
    from aiops_diagnostics.operator import operator_tools

    key = (digest, python_minor)
    with _verified_application(archive, digest, python_minor) as stream:
        cached = _cache_get(_OPERATOR_PROTOCOL_CACHE, key)
        if cached is not None:
            return dict(cached)
        _manifest_from_verified_stream(stream, digest, python_minor)
        stream.seek(0)
        with tarfile.open(fileobj=stream) as bundle:
            member = next(
                m for m in bundle if m.isfile() and m.name.startswith("wheelhouse/aiops_diagnostics-")
            )
            wheel_bytes = bundle.extractfile(member).read()
    error = "incompatible operator protocol in artifact"
    try:
        with zipfile.ZipFile(io.BytesIO(wheel_bytes)) as wheel:
            if any(member.file_size > 4 * 1024**2 for member in wheel.infolist()):
                raise ValueError(error)

            def read(name):
                path = "aiops_diagnostics/operator/" + name
                members = [m for m in wheel.infolist() if m.filename == path]
                if len(members) != 1:
                    raise ValueError(error)
                return wheel.read(members[0]).decode("utf-8")

            proto = {
                "sop": read("operator_sop.md"),
                "tools": operator_tools._parse(read("operator_tools.json")),
            }
            constants = {"SCHEMA", "HISTORY_POLICY", "INSTRUCTIONS"}
            for node in ast.parse(read("operator_agent.py")).body:
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        if isinstance(target, ast.Name) and target.id in constants:
                            value = node.value
                            if (
                                target.id.lower() in proto
                                or not isinstance(value, ast.Constant)
                                or not isinstance(value.value, str)
                                or not value.value.strip()
                            ):
                                raise ValueError(error)
                            proto[target.id.lower()] = value.value
            if not all(k.lower() in proto for k in constants) or not proto["sop"].strip():
                raise ValueError(error)
    except (
        zipfile.BadZipFile,
        TypeError,
        KeyError,
        SyntaxError,
        ValueError,
        RuntimeError,
        zlib.error,
        EOFError,
        RecursionError,
    ) as exc:
        raise ValueError(error) from exc
    _cache_put(_OPERATOR_PROTOCOL_CACHE, key, proto)
    return dict(proto)


def _installer_manifest_from_verified_stream(stream, digest):
    cached = _cache_get(_INSTALLER_CACHE, digest)
    if cached is not None:
        return cached
    stream.seek(0)
    with tarfile.open(fileobj=stream) as bundle:
        files = {}
        size = 0
        for index, member in enumerate(bundle):
            if index >= 9:
                raise ValueError("too many installer members")
            if member.name == "." and member.isdir():
                continue
            name = member.name.removeprefix("./")
            size += member.size
            if (
                not member.isfile()
                or name
                not in {
                    "REVISION",
                    "SHA256SUMS",
                    "install.py",
                    "runtime_check.py",
                    "probe.py",
                    "artifact_checks.py",
                    "task.py",
                    "publication.py",
                }
                or name in files
                or size > 8 * 1024**2
            ):
                raise ValueError("invalid installer member")
            files[name] = bundle.extractfile(member).read()
        required = {"REVISION", "SHA256SUMS", "install.py", "runtime_check.py", "probe.py"}
        if not required <= files.keys():
            raise ValueError("installer files missing")
        checks = {}
        for line in files["SHA256SUMS"].decode().splitlines():
            sha, name = line.split("  ", 1)
            if not re.fullmatch(r"[a-f0-9]{64}", sha) or name in checks:
                raise ValueError("invalid installer checksums")
            checks[name] = sha
        if set(checks) != files.keys() - {"SHA256SUMS"} or any(
            hashlib.sha256(files[name]).hexdigest() != sha for name, sha in checks.items()
        ):
            raise ValueError("installer member mismatch")
        revision = files["REVISION"].decode().strip()
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError("invalid installer revision")
        _cache_put(_INSTALLER_CACHE, digest, revision)
        return revision


def installer_manifest(archive, digest):
    regular(archive)
    if archive.stat().st_size > 8 * 1024**2:
        raise ValueError("installer too large")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("installer digest mismatch")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("installer digest mismatch")
        return _installer_manifest_from_verified_stream(stream, digest)


def candidate_files(archive, digest, environment):
    """读取三文件停用候选包；外层摘要由受管调用者明确提供。"""
    from zoneinfo import ZoneInfo

    regular(archive)
    with archive.open("rb") as stream:
        raw = stream.read(10 * 1024**2 + 1)
    if len(raw) > 10 * 1024**2 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("candidate archive digest mismatch")
    files = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw)) as bundle:
            for index, member in enumerate(bundle):
                if (
                    index >= 3
                    or member.name not in {"production.env", "environment.json", "manifest.json"}
                    or not member.isfile()
                    or member.name in files
                    or member.size > (8 * 1024**2 if member.name == "environment.json" else 1048576)
                ):
                    raise ValueError("invalid candidate member")
                files[member.name] = bundle.extractfile(member).read()
        if set(files) != {"production.env", "environment.json", "manifest.json"}:
            raise ValueError("candidate files missing")

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate candidate field")
                result[key] = value
            return result

        body = json.loads(files["manifest.json"], object_pairs_hook=unique)
        if (
            set(body)
            != {
                "schema",
                "scope",
                "timezone",
                "plan_id",
                "plan_digest",
                "draft_revision",
                "registry_revision",
                "executable",
                "projection_sha256",
                "projected_config_sha256",
                "projected_registry_sha256",
            }
            or body["schema"] != "aiops-environment-candidate/1"
            or body["scope"] != "bootstrap-configuration-only"
            or body["executable"] is not False
            or not re.fullmatch(r"plan_[0-9a-f]{32}", body["plan_id"])
            or not re.fullmatch(r"[0-9a-f]{64}", body["plan_digest"])
            or any(type(body[k]) is not int or body[k] < 1 for k in ("draft_revision", "registry_revision"))
        ):
            raise ValueError("invalid candidate manifest")
        ZoneInfo(body["timezone"])
        checks = {
            name: hashlib.sha256(files[name]).hexdigest() for name in ("production.env", "environment.json")
        }
        if (
            checks["production.env"] != body["projected_config_sha256"]
            or checks["environment.json"] != body["projected_registry_sha256"]
            or hashlib.sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest()
            != body["projection_sha256"]
        ):
            raise ValueError("candidate member digest mismatch")
        directory = json.loads(files["environment.json"], object_pairs_hook=unique)
        rows = directory["environments"]
        if (
            len(rows) != 1
            or rows[0]["id"] != environment
            or rows[0]["enabled"] is not False
            or directory["managers"]
            or any(t["enabled"] is not False for t in rows[0]["tenants"])
        ):
            raise ValueError("candidate environment mismatch or enabled")
        return files, body
    except (tarfile.TarError, EOFError, zlib.error, KeyError, TypeError) as exc:
        raise ValueError("invalid candidate archive") from exc


def runtime_files(archive, digest, environment):
    """读取D30固定运行包；不执行内容，语义由候选venv继续验证。"""
    regular(archive)
    if archive.stat().st_size > 8 * 1024**2:
        raise ValueError("runtime archive too large")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("runtime archive digest mismatch")
    required = {
        "operator-manifest.json",
        "operator-profiles.json",
        "consumer-targets.json",
        "registrations.json",
    }
    files = {}
    with tarfile.open(archive) as bundle:
        for index, member in enumerate(bundle):
            if (
                index >= 8
                or member.name
                not in required
                | {"manifest.json", "agent-runs.json", "operator-model.json", "consumer-model.json"}
                or not member.isfile()
                or member.name in files
                or member.size > 1048576
            ):
                raise ValueError("invalid runtime member")
            files[member.name] = bundle.extractfile(member).read()
    if "operator-model.json" in files or "consumer-model.json" in files:
        required.update(("operator-model.json", "consumer-model.json"))
    if "agent-runs.json" in files:
        required.add("agent-runs.json")
    if set(files) != required | {"manifest.json"}:
        raise ValueError("runtime files missing")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate runtime field")
            result[key] = value
        return result

    for raw in files.values():
        if not isinstance(json.loads(raw, object_pairs_hook=unique), dict):
            raise ValueError("runtime JSON object required")
    body = json.loads(files["manifest.json"])
    if (
        not isinstance(body, dict)
        or body.get("schema") not in {"aiops-environment-runtime/1", "aiops-environment-runtime/2"}
        or body.get("scope") != "runtime-wiring-only"
        or body.get("environment") != environment
        or any(body.get(k) is not False for k in ("executable", "installed", "activated"))
        or not isinstance(body.get("tenant_id"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", body["tenant_id"])
        or not re.fullmatch(r"plan_[0-9a-f]{32}", str(body.get("plan_id")))
        or not re.fullmatch(r"[0-9a-f]{64}", str(body.get("plan_digest")))
        or body.get("files") != {n: hashlib.sha256(files[n]).hexdigest() for n in required}
    ):
        raise ValueError("invalid runtime manifest or member digest")
    if body["schema"] == "aiops-environment-runtime/2" and any(
        not isinstance(body.get(key), str) or not re.fullmatch(r"[a-f0-9]{64}", body[key])
        for key in ("source_runtime_sha256", "previous_runtime_sha256")
    ):
        raise ValueError("runtime composition provenance missing")
    return files, body


def compose_runtime(
    previous,
    previous_sha,
    incoming,
    incoming_sha,
    environment,
    replaceable_tenants=(),
    shared_update=False,
):
    """只累积同环境新租户的运行目标；共享执行资源不得顺带变化。

    共享成员只保护在用租户：调用方以目录证明环境与全部既有租户停用时
    （shared_update），本次安装即配置维护窗口，共享字节允许随候选更新。
    """
    before, previous_manifest = runtime_files(previous, previous_sha, environment)
    after, manifest = runtime_files(incoming, incoming_sha, environment)
    if manifest["schema"] != "aiops-environment-runtime/1":
        raise ValueError("incoming runtime must be original candidate")
    shared = (set(before) | set(after)) - {"manifest.json", "registrations.json", "consumer-targets.json"}
    if not shared_update and any(before.get(name) != after.get(name) for name in shared):
        raise ValueError("shared runtime change requires separate configuration window")
    existing = json.loads(before["consumer-targets.json"])["targets"]
    proposed = json.loads(after["consumer-targets.json"])["targets"]
    if len(proposed) != 1:
        raise ValueError("one candidate tenant required")
    candidate = proposed[0]
    if candidate.get("tenant_id") != manifest["tenant_id"] or candidate.get("environment") != environment:
        raise ValueError("candidate target scope mismatch")
    same = [row for row in existing if row.get("tenant_id") == candidate["tenant_id"]]
    if same and same != [candidate]:
        # 未开通租户的既有行是被消费的候选身份；重铸候选可原位替换。已开通租户仍拒绝。
        if candidate["tenant_id"] not in replaceable_tenants:
            raise ValueError("existing tenant runtime cannot be replaced by candidate")
        existing = [row for row in existing if row.get("tenant_id") != candidate["tenant_id"]]
        same = []
    if any(
        row.get("app_id") == candidate["app_id"] and row.get("tenant_id") != candidate["tenant_id"]
        for row in existing
    ):
        raise ValueError("runtime application already owned")
    if before == after or (
        previous_manifest.get("source_runtime_sha256") == incoming_sha
        and before["registrations.json"] == after["registrations.json"]
        and same == [candidate]
    ):
        return previous.read_bytes(), previous_sha
    if not same:
        existing.append(candidate)
    after["consumer-targets.json"] = (
        json.dumps({"schema": "aiops-consumer-targets/1", "targets": existing}, sort_keys=True).encode()
        + b"\n"
    )
    manifest.update(
        schema="aiops-environment-runtime/2",
        source_runtime_sha256=incoming_sha,
        previous_runtime_sha256=previous_sha,
        files={
            name: hashlib.sha256(raw).hexdigest() for name, raw in after.items() if name != "manifest.json"
        },
    )
    after["manifest.json"] = json.dumps(manifest, sort_keys=True).encode() + b"\n"
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as bundle:
        for name, raw in sorted(after.items()):
            member = tarfile.TarInfo(name)
            member.mode, member.size = 0o600, len(raw)
            bundle.addfile(member, io.BytesIO(raw))
    raw = output.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


INSTALLATION_ERRORS = {
    "runtime operator protocol mismatch": "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH",
    "candidate installation cannot replace an active tenant": (
        "ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED"
    ),
    "candidate cannot replace active tenant": "ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED",
    "baseline changed": "ENVIRONMENT_INSTALLATION_BASELINE_CHANGED",
    **{
        word: "ENVIRONMENT_INSTALLATION_HEALTH_FAILED"
        for word in (
            "service stop unconfirmed",
            "candidate health refused",
            "health identity not confirmed",
            "candidate network isolation missing",
            "health check",
            "readiness",
        )
    },
}


def _decode_diagnostic(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else ""


def _diagnostic_texts(detail):
    """提取异常链与嵌套子进程输出中的诊断文本（优先子进程输出，再看异常消息）。"""
    if not isinstance(detail, BaseException):
        text = _decode_diagnostic(detail) if isinstance(detail, (str, bytes)) else str(detail or "")
        return [text] if text else []
    seen = set()
    stack = [detail]
    nested_outputs = []
    messages = []
    cmd_fallbacks = []
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        has_subproc_payload = False
        for attr in ("stderr", "output", "stdout"):
            text = _decode_diagnostic(getattr(current, attr, None))
            if text:
                nested_outputs.append(text)
                has_subproc_payload = True
        message = str(current)
        if message:
            if has_subproc_payload or hasattr(current, "cmd"):
                cmd_fallbacks.append(message)
            else:
                messages.append(message)
        context = getattr(current, "__context__", None)
        cause = getattr(current, "__cause__", None)
        if context is not None:
            stack.append(context)
        if cause is not None:
            stack.append(cause)
        nested = getattr(current, "exceptions", None)
        if nested:
            stack.extend(reversed(nested))
    return nested_outputs + messages + cmd_fallbacks


def _match_installation_error(text):
    lower = text.lower()
    for code in dict.fromkeys(INSTALLATION_ERRORS.values()):
        if code.lower() in lower:
            return code
    for phrase, code in INSTALLATION_ERRORS.items():
        if phrase in lower:
            return code
    return None


def installation_error_code(detail):
    for text in _diagnostic_texts(detail):
        code = _match_installation_error(text)
        if code is not None:
            return code
    return "ENVIRONMENT_INSTALLATION_OBSERVATION_REQUIRED"
