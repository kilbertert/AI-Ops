"""停用目标的受管管家试运行；正常身份与工件限定本次任务，不改变普通准入。"""

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from aiops_diagnostics.common.bounded_http import (
    ErrorMapping,
    RequestSpec,
    parse_code_data_envelope,
    request_json,
)
from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.dify import (
    DifyWorkspaces,
    SelfServiceStore,
    TrialInitiator,
    build_trial_scope,
)
from aiops_diagnostics.execution.node_publication import NodeTarget, all_targets, operator_snapshot
from aiops_diagnostics.execution.operator_profiles import approved_model_names
from aiops_diagnostics.gateway.metrics_store import ROUTE_TRIAL
from aiops_diagnostics.onboarding.artifacts import runtime_files
from aiops_diagnostics.onboarding.projection import oci_runtime, validate_candidate
from aiops_diagnostics.operator.cpms_task_store import CANDIDATE_PREFIX
from aiops_diagnostics.operator.operator_cpms import OperatorRefused


@dataclass(frozen=True)
class InstalledCandidate(NodeTarget):
    """停用环境的验收工件；仅供原生验收，不创建可发布指针。"""

    engine: str = "native"
    route_revision: int = 0

    @property
    def key(self):
        return CANDIDATE_PREFIX + self.app_id

    @classmethod
    def from_target(cls, target, revision):
        return cls(**asdict(target), route_revision=revision)


class TrialRefused(OperatorRefused):
    pass


def identity(context, bearer):
    def refused(_):
        return TrialRefused("ENVIRONMENT_TRIAL_LOGIN_REQUIRED")

    base = Settings.from_config(context.settings.server_config_file).upms.base_url
    body = request_json(
        RequestSpec(
            url=base.rstrip("/") + "/user/info",
            headers={"Authorization": "Bearer " + bearer, "client-type": "admin"},
            timeout=8,
            max_read_bytes=1048576,
            follow_redirects=False,
        ),
        mapping=ErrorMapping(
            auth_rejected=refused,
            http_error=refused,
            unavailable=refused,
            invalid_body=refused,
            invalid_envelope=refused,
        ),
        envelope=parse_code_data_envelope,
    )
    user = body.get("sysUser") if isinstance(body, dict) else None
    if (
        not isinstance(user, dict)
        or not user.get("id")
        or not user.get("tenantId")
        or str(user["tenantId"]) == TrialInitiator.PLATFORM_TENANT_SENTINEL
    ):
        raise TrialRefused("ENVIRONMENT_TRIAL_LOGIN_REQUIRED")
    initiator = TrialInitiator(
        str(user["id"]), str(user["tenantId"]), str(user.get("type") or ""), str(user.get("username") or "")
    )
    return build_trial_scope(initiator, operator_scope=context.runtime._trial_operator_scope)


def target(context, app_id, expected_sha256):
    settings = context.settings
    from aiops_diagnostics.onboarding.wizard_target_seed import config_root

    root = config_root(settings.environment)
    installation = Path(f"/opt/aiops-access-{settings.environment}")
    if (
        not settings.server_config_file
        or Path(settings.server_config_file) != root / "production.env"
        or settings.environment_registry_file != str(root / "registry/environment.json")
        or settings.operator_profiles_file != str(root / "runtime/operator-profiles.json")
        or settings.execution_environment != settings.environment
        or (installation / "pending.json").exists()
    ):
        raise TrialRefused("ENVIRONMENT_TRIAL_NOT_INSTALLED")
    receipt = root / "runtime/installed-receipt.json"
    oci = receipt.exists() or receipt.is_symlink()
    if oci:
        if settings.role != "customer-edge" or (installation / "current/manifest.json").exists():
            raise TrialRefused("ENVIRONMENT_TRIAL_NOT_INSTALLED")
        files, manifest, _ = oci_runtime(root, settings.environment, expected_sha256)
        owner = "wizard-worker"
        manifest_text = manifest["operator_manifest_text"]
        build_path = receipt
    else:
        build_path = installation / "current/manifest.json"
        if (
            not build_path.is_file()
            or json.loads(build_path.read_bytes())["version"] != __import__("aiops_diagnostics").__version__
        ):
            raise TrialRefused("ENVIRONMENT_TRIAL_NOT_INSTALLED")
        files, manifest = runtime_files(root / "runtime/runtime.tar", expected_sha256, settings.environment)
        validate_candidate(
            root / "production.env",
            root / "registry/environment.json",
            settings.environment,
            runtime=root / "runtime",
            candidate_tenant=manifest["tenant_id"],
        )
        manifest_text = files["operator-manifest.json"].decode()
        owner = "environment-runtime"
    registration = json.loads(files["registrations.json"])
    if registration["operator_app_id"] != app_id:
        raise TrialRefused("ENVIRONMENT_TRIAL_APP_MISMATCH")
    row = SelfServiceStore(settings.database_file).app(app_id)
    if (
        not row
        or row["entry"] != "operator"
        or row["environment"] != settings.environment
        or row["tenant_id"] != manifest["tenant_id"]
        or row["workspace_id"] != registration["workspace_id"]
        or row["profile_id"] != "operator-" + settings.environment
        or row["revision"] != 1
        or row["created_by"] != owner
    ):
        raise TrialRefused("ENVIRONMENT_TRIAL_APP_MISMATCH")
    workspace = DifyWorkspaces(settings.database_file).row(manifest["tenant_id"], settings.environment)
    consumer = SelfServiceStore(settings.database_file).app(registration["consumer_app_id"])
    if (
        not workspace
        or workspace["workspace_id"] != registration["workspace_id"]
        or workspace["setup_state"] != "created"
        or not consumer
        or any(
            consumer[k] != expected
            for k, expected in {
                "tenant_id": manifest["tenant_id"],
                "environment": settings.environment,
                "workspace_id": registration["workspace_id"],
                "entry": "consumer",
                "created_by": owner,
                "revision": 1,
            }.items()
        )
    ):
        raise TrialRefused("ENVIRONMENT_TRIAL_APP_MISMATCH")
    expected = next(
        (t for t in all_targets(settings) if t.app_id == app_id and t.environment == settings.environment),
        None,
    )
    if expected is None or expected.entry != "operator" or expected.tenant_id != manifest["tenant_id"]:
        raise TrialRefused("ENVIRONMENT_TRIAL_APP_MISMATCH")
    allowed = approved_model_names(settings) or getattr(
        getattr(context, "agent_manager", None), "allowed_models", ()
    )
    if "agent_spec" not in operator_snapshot(manifest_text, allowed):
        raise TrialRefused("ENVIRONMENT_TRIAL_MANIFEST_INVALID")
    binding = InstalledCandidate.from_target(expected, row["revision"])
    fingerprint = tuple(
        hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (
            root / "production.env",
            root / "registry/environment.json",
            build_path,
        )
    )
    return expected, binding, manifest_text, row, fingerprint, workspace, consumer


def start(context, payload):
    from aiops_diagnostics.gateway.chat_job_runner import execute_native_agent_qa
    from aiops_diagnostics.gateway.gateway_runtime import JobRegistration

    if (
        set(payload) != {"app_id", "runtime_sha256", "company_token", "question"}
        or any(not isinstance(payload[k], str) or not payload[k] for k in payload)
        or len(payload["question"]) > 4000
        or len(payload["company_token"]) > 8192
    ):
        raise TrialRefused("ENVIRONMENT_TRIAL_INVALID")
    app_id, sha, bearer = payload["app_id"], payload["runtime_sha256"], payload["company_token"]
    snapshot = target(context, app_id, sha)
    expected, binding, manifest, row = snapshot[:4]
    caller = identity(context, bearer)
    if caller.effective_tenant_id != row["tenant_id"]:
        raise TrialRefused("ENVIRONMENT_TRIAL_SCOPE_MISMATCH")
    end = time.monotonic() + 300

    def authorize():
        if time.monotonic() >= end:
            raise TrialRefused("ENVIRONMENT_TRIAL_EXPIRED")
        try:
            current = target(context, app_id, sha)
            fresh = identity(context, bearer)
        except (ValueError, RuntimeError, OSError) as exc:
            raise TrialRefused("ENVIRONMENT_TRIAL_CHANGED") from exc
        if time.monotonic() >= end:
            raise TrialRefused("ENVIRONMENT_TRIAL_EXPIRED")
        if current != snapshot or fresh.scope_fingerprint != caller.scope_fingerprint:
            raise TrialRefused("ENVIRONMENT_TRIAL_CHANGED")
        return fresh

    from aiops_diagnostics.onboarding.operator_trial_broker import open_candidate

    remote = (
        getattr(context.settings, "role", "") == "customer-edge"
        and getattr(context.runtime, "_native_model_step", None) is None
    )
    qa = context.operator_cpms.start(
        caller,
        binding,
        "",
        payload["question"],
        bearer=bearer,
        authorize=authorize,
        base=expected.cpms_base_url,
        proxy=expected.proxy_base_url,
        registration=JobRegistration(route_type=ROUTE_TRIAL),
        trial_manifest=manifest,
        candidate=True,
        open_candidate=open_candidate if remote else None,
        worker=execute_native_agent_qa,
    )
    return {
        "trial_id": qa["qa_id"],
        "status": qa["status"],
        "environment": binding.environment,
        **({"candidate": qa["candidate"], "run_id": qa["candidate"]["run_id"]} if remote else {}),
        "scope": "inactive-operator-business-trial",
        "activated": False,
    }


def read(context, payload):
    if set(payload) != {"app_id", "trial_id"} or any(not isinstance(v, str) for v in payload.values()):
        raise TrialRefused("ENVIRONMENT_TRIAL_INVALID")
    run = context.agent_run_store.by_qa(payload["trial_id"])
    with context.operator_cpms.lock:
        context.operator_cpms._prune()
        lease = context.operator_cpms.candidate_authorizations.get(run.run_id) if run else None
    if not lease or run.publication_app_id != payload["app_id"]:
        raise TrialRefused("ENVIRONMENT_TRIAL_NOT_FOUND")
    authorize = lease[0]
    caller = authorize()
    qa = context.store.get_assistant_question(payload["trial_id"], caller.scope_fingerprint)
    if not qa:
        raise TrialRefused("ENVIRONMENT_TRIAL_NOT_FOUND")
    result = None
    if qa["status"] == "completed":
        result = context.operator_cpms.authorize_readback(
            caller, payload["trial_id"], lease[1], candidate_authorize=authorize
        )
    return {
        "trial_id": payload["trial_id"],
        "status": qa["status"],
        "result": result,
        "error_code": qa.get("error_code"),
        "scope": "inactive-operator-business-trial",
        "activated": False,
    }
