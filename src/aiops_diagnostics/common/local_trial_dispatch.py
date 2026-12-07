"""经本机服务身份转交的候选操作；代理回环连接和跨宿主共享令牌不授予此权限。"""

import hashlib
import hmac
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from aiops_diagnostics.common.private_files import (
    ensure_private_directory,
    validate_private_file,
    write_private_text,
)


def requires_local_proof(action, role=None, capability=None, payload=None):
    oci_consumer_open = (
        action == "consumer-open"
        and isinstance(payload, dict)
        and isinstance(payload.get("candidate"), dict)
        and "runtime_sha256" in payload["candidate"]
    )
    return (
        action
        in {
            "operator-candidate-run",
            "operator-complete",
            "operator-validation-evidence",
            "publication-consumer-run",
            "publication-consumer-complete",
        }
        or oci_consumer_open
        or (
            role in (None, "customer-edge")
            and (
                action in {"start", "publication-operator-start", "publication-trial-start"}
                or action == "business-step"
                and capability in {"order", "offline"}
            )
        )
    )


@contextmanager
def local_proof(settings, body):
    directory = ensure_private_directory(Path(settings.database_file).parent / "trial-dispatch")
    nonce = secrets.token_hex(32)
    path = write_private_text(directory / nonce, hashlib.sha256(body).hexdigest())
    try:
        yield nonce
    finally:
        path.unlink(missing_ok=True)


def consume_proof(settings, nonce, body):
    if not re.fullmatch("[0-9a-f]{64}", nonce):
        raise ValueError("local trial dispatcher required")
    path = Path(settings.database_file).parent / "trial-dispatch" / nonce
    validate_private_file(path)
    if not 0 <= time.time() - path.stat().st_mtime <= 30 or not hmac.compare_digest(
        path.read_text(), hashlib.sha256(body).hexdigest()
    ):
        raise ValueError("local trial request changed")
    path.unlink()
