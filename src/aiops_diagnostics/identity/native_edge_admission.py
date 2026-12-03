"""客户边缘对中心发起一轮原生推理的专用来源凭据；不携带业务会话或回调地址。"""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Annotated, Literal

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import BaseModel, ConfigDict, StringConstraints

from aiops_diagnostics.common.deployment_environment import ENVIRONMENT_PATTERN
from aiops_diagnostics.common.environment_registry import EnvironmentRegistry
from aiops_diagnostics.common.scalar_rules import REFERENCE_PATTERN, unique_json_object
from aiops_diagnostics.identity.gateway_admission import Admission, request_digest

PATH = "/v1/internal/native-turns"
HEADER = "X-AIOps-Native-Assertion"
Fingerprint = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class NativeTurnRef(BaseModel):
    """中心只能凭登记环境和已签发的 run 取回规定范围内的输入，不能由边缘指定目的地。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    environment: Annotated[str, StringConstraints(pattern=ENVIRONMENT_PATTERN.pattern)]
    tenant_id: Annotated[str, StringConstraints(pattern=f"^{REFERENCE_PATTERN.pattern}$")]
    entry: Literal["consumer", "operator"]
    run_id: Annotated[str, StringConstraints(pattern=r"^run_[A-Za-z0-9_-]{43}$")]
    scope_fingerprint: Fingerprint
    spec_fingerprint: Fingerprint


class NativeEdgeAdmission(Admission):
    token_type = "aiops-native-turn+jwt"
    audience = "aiops-native-inference"

    def admit(self, scope, body: bytes, *, tenant_id: str, registry: EnvironmentRegistry) -> NativeTurnRef:
        """公钥、试点租户与目录由控制面选定，不从请求头或报文选密钥、环境或租户。"""
        if (
            scope["method"] != "POST"
            or scope.get("raw_path") != PATH.encode()
            or scope.get("query_string")
            or len(body) > 1024
        ):
            raise ValueError("invalid native turn request")
        assertions = []
        for key, value in scope["headers"]:
            name = key.lower()
            if name == HEADER.lower().encode():
                assertions.append(value.decode("ascii"))
            elif name.startswith(b"x-aiops-") or name in {
                b"authorization",
                b"proxy-authorization",
                b"cookie",
                b"third-session",
                b"x-third-session",
            }:
                raise ValueError("user credentials not permitted")
        if len(assertions) != 1:
            raise ValueError("native assertion required")
        self.verify(assertions[0], request_digest(scope, body))
        ref = NativeTurnRef.model_validate(json.loads(body, object_pairs_hook=unique_json_object))
        if (
            ref.environment != self.environment
            or ref.environment != registry.environment
            or ref.tenant_id != tenant_id
        ):
            raise ValueError("native pilot scope mismatch")
        registry.require(ref.tenant_id)
        return ref


def signed_request(ref: NativeTurnRef, *, issuer: str, kid: str, private_key: rsa.RSAPrivateKey):
    """生成固定 POST 的正文和专用 HTTP 头，不接收客户端头，也不接收上游 URL。"""
    if private_key.key_size < 2048:
        raise ValueError("native admission requires RSA >= 2048")
    body = ref.model_dump_json().encode()
    scope = {
        "method": "POST",
        "path": PATH,
        "raw_path": PATH.encode(),
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    now = int(time.time())

    def enc(raw: bytes) -> bytes:
        return base64.urlsafe_b64encode(raw).rstrip(b"=")

    header = {"alg": "RS256", "typ": NativeEdgeAdmission.token_type, "kid": kid}
    claims = {
        "iss": issuer,
        "aud": NativeEdgeAdmission.audience,
        "environment": ref.environment,
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
        "request_sha256": request_digest(scope, body),
    }
    parts = b".".join(enc(json.dumps(obj, separators=(",", ":")).encode()) for obj in (header, claims))
    signature = private_key.sign(parts, padding.PKCS1v15(), hashes.SHA256())
    return body, {"Content-Type": "application/json", HEADER: (parts + b"." + enc(signature)).decode("ascii")}
