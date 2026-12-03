"""原生推理委派只认已经登记的边缘身份；源证明不能替代业务授权。"""

import json
import sqlite3

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError

from aiops_diagnostics.common.environment_registry import EnvironmentRegistry, EnvironmentRegistryError
from aiops_diagnostics.identity.gateway_admission import Admission, request_digest
from aiops_diagnostics.identity.native_edge_admission import (
    HEADER,
    PATH,
    NativeEdgeAdmission,
    NativeTurnRef,
    signed_request,
)


@pytest.fixture
def pilot(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    trust = tmp_path / "trust.json"
    trust.write_text(
        json.dumps(
            {
                "environment": "edge-a",
                "issuer": "edge-a-native",
                "keys": {
                    "v1": key.public_key()
                    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
                    .decode()
                },
            }
        )
    )
    trust.chmod(0o600)
    registry = tmp_path / "registry.json"

    def enable(enabled):
        registry.write_text(
            json.dumps(
                {
                    "schema": "aiops-environment-registry/1",
                    "revision": 1,
                    "audit": [{"revision": 1, "actor": "test", "at": "2026-12-03T00:00:00+00:00"}],
                    "environments": [
                        {
                            "id": "edge-a",
                            "enabled": True,
                            "gateway_url": "https://edge.example",
                            "cpms_base_url": "https://cpms.example",
                            "config_ref": "/config/a",
                            "tenants": [{"id": "t1", "enabled": enabled}],
                        }
                    ],
                }
            )
        )
        registry.chmod(0o600)

    enable(True)
    admission = NativeEdgeAdmission(trust, "edge-a", tmp_path / "state" / "replay.db")
    ref = NativeTurnRef(
        environment="edge-a",
        tenant_id="t1",
        entry="operator",
        run_id="run_" + "x" * 43,
        scope_fingerprint="a" * 64,
        spec_fingerprint="b" * 64,
    )

    def send(turn):
        body, headers = signed_request(turn, issuer="edge-a-native", kid="v1", private_key=key)
        return (
            {
                "method": "POST",
                "path": PATH,
                "raw_path": PATH.encode(),
                "query_string": b"",
                "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            },
            body,
            headers[HEADER],
        )

    return (
        admission,
        ref,
        send,
        {"registry": EnvironmentRegistry(registry, "edge-a"), "tenant_id": "t1"},
        enable,
        trust,
    )


def test_pilot_receipt_requires_live_tenant_and_is_not_a_company_assertion(pilot):
    admission, ref, send, kwargs, enable, trust = pilot
    scope, body, assertion = send(ref)
    company = Admission(trust, "edge-a", admission.database)
    with pytest.raises(ValueError):
        company.verify(assertion, request_digest(scope, body))
    assert admission.admit(scope, body, **kwargs) == ref
    reopened = NativeEdgeAdmission(trust, "edge-a", admission.database)
    with pytest.raises(sqlite3.IntegrityError):
        reopened.admit(scope, body, **kwargs)
    enable(False)
    scope, body, _ = send(ref)
    with pytest.raises(EnvironmentRegistryError):
        admission.admit(scope, body, **kwargs)


def test_pilot_rejects_other_tenant_body_changes_and_forwarded_credentials(pilot):
    admission, ref, send, kwargs, _, _trust = pilot
    scope, body, _ = send(ref.model_copy(update={"tenant_id": "t2"}))
    with pytest.raises(ValueError, match="scope mismatch"):
        admission.admit(scope, body, **kwargs)
    scope, body, _ = send(ref)
    with pytest.raises((ValueError, InvalidSignature)):
        admission.admit(scope, body.replace(b'"operator"', b'"consumer"'), **kwargs)
    for header in (
        b"authorization",
        b"x-third-session",
        b"third-session",
        b"cookie",
        b"x-aiops-console-session",
    ):
        decorated = {**scope, "headers": [*scope["headers"], (header, b"sentinel")]}
        with pytest.raises(ValueError, match="credentials"):
            admission.admit(decorated, body, **kwargs)
    with pytest.raises(ValidationError):
        NativeTurnRef.model_validate(dict(ref.model_dump(), callback_url="https://example.test"))
