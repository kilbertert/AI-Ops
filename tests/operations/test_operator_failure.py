"""原生模型失败通过真实 Gateway 交付；拒绝不释放结果或凭据。"""

import pytest

from aiops_diagnostics.common.model_request import ModelRequestError, ModelTurnResult
from aiops_diagnostics.operator import operator_cpms
from operations.test_operator_cpms import HEADERS, ORDER, environment, terminal


@pytest.mark.parametrize("with_order", [True, False])
@pytest.mark.parametrize(
    "reason,code",
    [
        ("quota_exhausted", "OPERATOR_MODEL_QUOTA_EXHAUSTED"),
        ("auth_rejected", "MODEL_AUTH_REJECTED"),
        ("unavailable", "MODEL_UNAVAILABLE"),
        ("truncated", "MODEL_OUTPUT_TRUNCATED"),
        ("unexpected", "NATIVE_AGENT_FAILED"),
    ],
)
def test_native_failure_reaches_caller_without_evidence(tmp_path, monkeypatch, with_order, reason, code):
    with environment(tmp_path, monkeypatch) as f:
        attempts = []

        def refused(**kwargs):
            attempts.append(1)
            if reason == "truncated":
                return ModelTurnResult(content="incomplete private content", finish_reason="length")
            if reason == "unexpected":
                raise ValueError("private_upstream")
            raise ModelRequestError(reason, 429 if reason == "quota_exhausted" else 503)

        f["ctx"].runtime._native_model_step = refused
        posted = f["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "请核对本轮记录", **({"order_no": ORDER} if with_order else {})},
        )
        assert posted.status_code == 202
        qa = posted.json()["qa_id"]
        final = terminal(f, qa)
        assert final.json()["status"] == "failed" and final.json()["error"]["code"] == code, final.text
        assert not final.json()["result"] and len(attempts) == 1 and "private" not in final.text
        run = f["ctx"].agent_run_store.by_qa(qa)
        assert run.state == "failed" and not run.snapshot
        with pytest.raises(operator_cpms.OperatorRefused, match="OPERATOR_RESULT_UNAVAILABLE"):
            f["ctx"].operator_cpms.authorize_readback(f["resolver"].current, qa, "operator-private")
        if reason == "quota_exhausted":
            assert "额度不足" in final.json()["error"]["message"] and not final.json()["error"]["retryable"]
