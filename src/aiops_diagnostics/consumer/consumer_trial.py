"""在临时 Chatflow 执行草稿，沿用源路由与试用身份，不推进正式版本。

按 ADR-0383 仅支持 ``callback_version == 6`` 官方 Agent 试运行；旧版 v1–5 试运行路径已退役。
按 ADR-0384 统一经 ``TurnGuard`` 协议驱动权限核验、临时应用创建与资源释放，
Studio 预览默认使用 ``StudioTrialTurnGuard``，停用候选由 ``onboarding`` 注入 ``CandidateTurnGuard``。
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, replace

from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION
from aiops_diagnostics.consumer import consumer_agent, consumer_knowledge
from aiops_diagnostics.consumer.consumer_knowledge import _binding_identity
from aiops_diagnostics.dify import (
    ConsoleApiSettings,
    DifyChatflowClient,
    DifyConsoleAdmin,
    DifyDslClient,
    DifyRunSpec,
    TrialResult,
    still_valid,
    workflow_content,
)
from aiops_diagnostics.execution.agent_runs import scope_to_json
from aiops_diagnostics.execution.chat_data_grant import DataGrantStore
from aiops_diagnostics.execution.chat_execution import ChatBinding, ChatRunUnavailable
from aiops_diagnostics.execution.turn_guard import StudioTrialTurnGuard, TurnGuard


@dataclass
class ConsumerTrial:
    dsl: str
    source: object
    route: object
    content: dict
    question: str
    binding: ChatBinding | None = None
    draft: bool = False
    authorize: object = None
    guard: TurnGuard | None = None
    published: object = None

    def fingerprint(self):
        return hashlib.sha256(
            json.dumps(
                {"graph": workflow_content(self.dsl), "content": self.content, "question": self.question},
                sort_keys=True,
            ).encode()
        ).hexdigest()

    def turn_guard(self, caller=None) -> TurnGuard:
        """返回本轮试运行守卫：优先复用外部注入的 ``TurnGuard``，否则构造 ``StudioTrialTurnGuard``。"""
        if self.guard is not None:
            if caller is not None and self.guard.caller is None:
                self.guard.caller = caller
            if self.binding is not None:
                self.guard.binding = self.binding
            return self.guard
        return StudioTrialTurnGuard(
            route=self.route,
            caller=caller,
            binding=self.binding,
            draft=self.draft,
            authorize_callback=self.authorize if callable(self.authorize) else None,
            knowledge_verifier=consumer_knowledge.require_available,
            knowledge_reader=consumer_knowledge.select_context,
        )

    def require_current(self, settings):
        self.turn_guard().verify_current(settings)

    def require_order(self, runtime, scope, order):
        self.turn_guard(scope).authorize_order(runtime, order)

    def execute(self, runtime, trial_id, scope, order, language):
        from aiops_diagnostics.gateway.gateway_runtime import JobRegistration

        guard = self.turn_guard(scope)
        admin = (
            DifyConsoleAdmin(ConsoleApiSettings(self.source.base_url, self.source.api_key))
            if self.published is None
            else None
        )
        grants = DataGrantStore(runtime.store.path)
        runs = runtime.dify_run_store
        app_id = ""
        run_id = "consumer_trial_" + secrets.token_hex(16)
        registration = JobRegistration(route_type="trial")
        runtime._qa_registrations[trial_id] = registration
        try:
            guard.verify_current(runtime.gateway_settings)
            if self.published is not None:
                app_id, workflow_id, key = self.published()
            else:

                def _record_app_id(allocated: str) -> None:
                    nonlocal app_id
                    app_id = allocated

                app_id = guard.prepare_temp_app(
                    admin,
                    self.source.workspace_id,
                    trial_id,
                    self.dsl,
                    on_app_id=_record_app_id,
                )
                client = DifyDslClient(replace(self.source, app_id=app_id))
                if not client.publish_workflow():
                    raise ValueError("temporary Chatflow publish failed")
                workflow_id = client.published_workflow_id()
                if workflow_content(client.export_dsl(workflow_id=workflow_id)) != workflow_content(self.dsl):
                    raise ValueError("trial graph changed")
                key = admin.app_service_key(self.source.workspace_id, app_id)
            callback_version = self.content.get("callback_version", MIN_SERVICEABLE_CALLBACK_VERSION)
            if type(callback_version) is not int or callback_version != MIN_SERVICEABLE_CALLBACK_VERSION:
                raise ChatRunUnavailable(
                    "CONSUMER_VERSION_UPGRADE_REQUIRED",
                    f"旧版 WF01 编排（callback_version < {MIN_SERVICEABLE_CALLBACK_VERSION}）已退役，"
                    f"请升级至 v{MIN_SERVICEABLE_CALLBACK_VERSION} 智能体编排后试运行",
                    http_status=409,
                )
            self.binding = ChatBinding(
                environment=self.route.environment,
                tenant_id=self.route.tenant_id,
                entry="consumer",
                scenario="consumer_service",
                engine="dify",
                app_id=app_id,
                workflow_id=workflow_id,
                agent_id=self.route.agent_id,
                agent_version_no=self.route.agent_version_no,
                route_revision=self.route.revision,
                content_snapshot=self.content["content"],
                knowledge_base_ids=tuple(self.content["knowledge_base_ids"]),
                callback_version=callback_version,
                live_order_status=self.content["live_order_status"],
                live_billing_record=self.content["live_billing_record"],
            )
            guard.binding = self.binding
            kind, live = "agent", bool(order)
            if order:
                guard.authorize_order(runtime, order)
            guard.verify_current(runtime.gateway_settings)
            current_trial = guard.read_job(runtime, trial_id)
            if registration.cancelled or not current_trial or current_trial["status"] != "running":
                raise ValueError("trial cancelled")
            token, grant = grants.issue(
                scope_fingerprint=scope.scope_fingerprint,
                order_no=order if live else "",
                environment=self.route.environment,
                tenant_id=scope.effective_tenant_id,
                qa_id=trial_id,
                workflow_id=workflow_id,
            )
            runs.issue_spec(
                DifyRunSpec(
                    run_id=run_id,
                    qa_id=trial_id,
                    scope_fingerprint=scope.scope_fingerprint,
                    scope_json=scope_to_json(scope),
                    binding_key=self.route.key,
                    order_no=order if live else "",
                    environment=self.route.environment,
                    tenant_id=scope.effective_tenant_id,
                    app_id=app_id,
                    workflow_id=workflow_id,
                    grant_id=grant.grant_id,
                    kind="service_trial",
                    route_revision=self.route.revision,
                    binding_digest=_binding_identity(self.binding),
                    language=language,
                    data_kind=kind,
                )
            )
            consumer_agent.initialize(
                runtime,
                run_id,
                {
                    "history": [],
                    "selected_order": order,
                    "historical_results_are_not_current": True,
                },
            )
            engine = DifyChatflowClient(runtime.gateway_settings.dify_chat_base_url)
            user = "trial:" + grant.grant_id

            def started(workflow_run_id, task_id, conversation_id, message_id):
                if not runs.bind_workflow(run_id, workflow_run_id=workflow_run_id, task_id=task_id):
                    raise ValueError("trial run changed")
                if not runs.bind_message(run_id, conversation_id, message_id):
                    raise ValueError("trial message changed")
                registration.interrupt = lambda: engine.stop(key=key, task_id=task_id, user=user)
                if registration.cancelled or runs.get(run_id).state != "running":
                    registration.interrupt()
                    raise ValueError("trial cancelled")

            inputs = {
                "language": language,
                "data_grant": token,
                "conversation_context": json.dumps(runs.context(run_id)["conversation"], ensure_ascii=False),
            }
            reply = engine.run(
                key=key,
                workflow_id=workflow_id,
                user=user,
                query=self.question,
                inputs=inputs,
                agent_final_node="answer",
                on_started=started,
            )
            if order:
                guard.authorize_order(runtime, order)
            guard.verify_current(runtime.gateway_settings)
            latest = runs.get(run_id)
            if (
                latest is None
                or latest.state != "running"
                or not still_valid(latest)
                or registration.cancelled
            ):
                raise ValueError("trial ended")
            context = runs.context(run_id)
            consumer_agent.require_evidence(runtime, scope, self.binding, context, guard=guard)
            answer = consumer_agent.final_answer(
                reply.answer, context, language=language, question=self.question
            )
            if not runs.store_snapshot(run_id, answer) or not runs.succeed(run_id):
                raise ValueError("trial result not stored")
            return TrialResult(
                "completed",
                {
                    "summary": "\n\n".join(b["text"] for b in answer["blocks"] if b.get("kind") == "text"),
                    "workflow_run_id": reply.workflow_run_id,
                    "task_id": reply.task_id,
                    "workflow_id": workflow_id,
                    "app_id": app_id,
                    "draft_sha256": self.fingerprint(),
                    "source_app_id": self.route.app_id,
                    "managed_draft": self.draft,
                    "knowledge_base_ids": list(self.binding.knowledge_base_ids),
                    "callback_version": self.binding.callback_version,
                },
                (),
                (),
                (),
                language,
            )
        except Exception:
            runs.fail(run_id, "trial_failed")
            raise
        finally:
            grants.revoke_for_qa(trial_id)
            runtime._qa_registrations.pop(trial_id, None)
            try:
                if app_id and self.published is None:
                    admin.delete_app(self.source.workspace_id, app_id)
            finally:
                guard.close()
