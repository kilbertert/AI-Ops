"""跨主机线协议和内核原语：原入口与新入口必须使用同一份实现。"""

import base64
from dataclasses import FrozenInstanceError, fields

import pytest

from aiops_diagnostics.common import deployment_environment as environment
from aiops_diagnostics.common.scalar_rules import readable_time
from aiops_diagnostics.common.turn_metadata import TurnCompletionMetadata
from aiops_diagnostics.conversation.conversation_store import TurnCompletionMetadata as StoreMetadata
from aiops_diagnostics.execution import remote_tool_protocol as remote
from aiops_diagnostics.execution import runner_tool_guards as guards
from aiops_diagnostics.execution import scoped_agent_runner as runner
from aiops_diagnostics.gateway import deployment_environment as gateway_environment
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord


def test_environment_identity_keeps_both_entry_points() -> None:
    for name in gateway_environment.__all__:
        assert getattr(gateway_environment, name) is getattr(environment, name)
    assert environment.require_deployment_identity(" a_1-2 ") == "a_1-2"
    assert environment.canonical_environment("a" * 32) == "a" * 32
    for invalid in ("a" * 33, "Prod", "prod.41", "prod/41", "-41", "41_"):
        with pytest.raises(ValueError) as exc:
            environment.canonical_environment(invalid)
        assert str(exc.value) == environment.ENVIRONMENT_FORMAT_MESSAGE
    with pytest.raises(ValueError, match="^AIOPS_GATEWAY_ENVIRONMENT is required$"):
        environment.require_deployment_identity("")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-02T00:15:00", "2026-12-02 00:15:00"),
        ("2026-12-02T00:15:00+08:00", "2026-12-01 16:15:00 UTC"),
        ("2026-12-02T00:15:00Z", "2026-12-02 00:15:00 UTC"),
        ("invalid", "invalid"),
        (None, "None"),
    ],
)
def test_readable_time(value: object, expected: str) -> None:
    assert readable_time(value) == expected


def test_metadata_matches_conversation_storage_contract() -> None:
    def contract(cls):
        return [(field.name, field.type, field.default) for field in fields(cls)]

    assert contract(TurnCompletionMetadata) == contract(StoreMetadata)
    metadata = TurnCompletionMetadata(status_qa_id="qa_1")
    assert not hasattr(metadata, "__dict__")
    with pytest.raises(FrozenInstanceError):
        metadata.token_count = 1


def test_runner_reexports_original_protocol_and_guard_names() -> None:
    for module, names in (
        (
            remote,
            (
                "MAX_REMOTE_TOOL_RESPONSE_BYTES",
                "REMOTE_TOOL_TOKEN_EXPIRE_SECONDS",
                "PAYLOAD_SIGNATURE_HEADER",
                "SCOPE_ENVELOPE_HEADER",
                "MAX_SCOPE_ENVELOPE_BYTES",
                "RemoteToolClient",
                "RemoteToolExecutor",
                "HttpRemoteToolClient",
                "SignedRemoteToolExecutor",
                "_coerce_hmac_secrets",
                "encode_scope_envelope",
                "decode_scope_envelope",
                "build_remote_tool_payload_signature",
                "verify_remote_tool_payload_signature",
            ),
        ),
        (
            guards,
            (
                "MAX_TOOL_RESULT_CHARS",
                "_ARGUMENT_FORBIDDEN_CHARS",
                "_token_present_in_text",
                "_validate_operator_order_reference",
                "_validate_question_substring_args",
                "_sanitize_summary_text",
                "ToolExecutionContext",
                "ToolExecutionResult",
                "ScopedToolExecutor",
            ),
        ),
    ):
        for name in names:
            assert getattr(runner, name) is getattr(module, name)
    assert remote.RemoteToolClient is remote.RemoteToolExecutor


def test_scope_envelope_round_trip() -> None:
    subject = SubjectRecord(b_user_id="user", tenant_id="tenant")
    scope = ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id="tenant",
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset(),
    )
    assert remote.decode_scope_envelope(remote.encode_scope_envelope(scope)) == scope
    empty_json_envelope = base64.urlsafe_b64encode(b"{}").decode("ascii")
    partial_json_envelope = base64.urlsafe_b64encode(b'{"caller":{}}').decode("ascii")
    for invalid in (
        None,
        "not-an-envelope",
        "x" * (remote.MAX_SCOPE_ENVELOPE_BYTES + 1),
        empty_json_envelope,
        partial_json_envelope,
    ):
        with pytest.raises(ValueError, match="scope envelope"):
            remote.decode_scope_envelope(invalid)


def test_signature_matches_wire_vector_and_binds_request() -> None:
    payload = dict(
        timestamp=123,
        environment="test",
        tenant_id="tenant",
        scope_fingerprint="fp",
        run_id="run",
        entry="consumer",
        tool_name="knowledge",
        arguments={"query": "问题"},
        scope_envelope="scope",
    )
    signature = remote.build_remote_tool_payload_signature("test-key", **payload)
    # v1 固定向量：不带定位信封的旧请求仍使用原签名。
    assert signature == "cfce41cd6e1947c8a25568cf6872a2fc5cd366895e0c603b380a2b7874fdaa20"
    assert remote.verify_remote_tool_payload_signature(signature, ["old", "test-key"], **payload)
    for field, changed in (
        ("arguments", {"query": "另一个问题"}),
        ("scope_envelope", "other"),
        ("caller_location_envelope", "location"),
        ("tenant_id", "other"),
        ("timestamp", 124),
    ):
        assert not remote.verify_remote_tool_payload_signature(
            signature, "test-key", **(payload | {field: changed})
        )
