"""站点工具走真实 Gateway 的授权、取数与证据回调；仅公司身份和 CPMS 合成。"""

from dataclasses import replace

import pytest

from aiops_diagnostics.identity.scope_context import DataScope
from operations.test_operator_cpms import (  # noqa: F401
    HEADERS,
    NODE_A_TOKEN,
    drive_native,
    operator,
    scope,
    tenant_owner,
    terminal,
)


@pytest.mark.parametrize("arguments", [{}, {"name": "天河"}, {"name": "站点"}, {"address": "站点"}])
@pytest.mark.parametrize("mode", ["scoped", "tenant", "empty", "wrong-site", "wrong-tenant"])
def test_site_tool_proxy_preserves_cpms_page_and_accepts_evidence(operator, monkeypatch, arguments, mode):  # noqa: F811
    f = operator
    if mode == "tenant":
        f["resolver"].current = tenant_owner()
    elif mode == "empty":
        f["resolver"].current = replace(
            scope(), data_scope=DataScope(type="organ", site_ids=()), scope_fingerprint=""
        )
    elif mode == "wrong-site":
        f["state"]["site"] = "SITE-X"
    elif mode == "wrong-tenant":
        f["state"]["tenant"] = "TENANT-X"
    if mode.startswith("wrong-"):
        f["state"]["site_ignore_filter"] = True
    calls = []

    def model(messages):
        payload = yield "cpms_site_search", arguments
        calls.append(payload)
        if mode.startswith("wrong-"):
            assert payload.get("status") == "refused" and "records" not in payload
            return "未获得可交付的站点资料。"
        page = payload["response"]["data"]
        assert page["current"] == 1 and page["size"] == 50
        assert page["records"] == (
            []
            if mode == "empty" or "站点" in arguments.values()
            else [
                {
                    "id": "SITE-1",
                    "tenantId": "TENANT-A",
                    "name": "天河测试站",
                    "address": "广州市天河区测试路",
                }
            ]
        )
        assert "PRIVATE" not in str(payload)
        return page["records"][0]["name"] if page["records"] else "本次未找到可见匹配站点。"

    drive_native(f, model)
    result = f["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": "查询天河站点"})
    assert result.status_code == 202, result.text
    qa = terminal(f, result.json()["qa_id"])
    if mode.startswith("wrong-"):
        assert "天河测试站" not in qa.text and "广州市" not in qa.text
        assert not (f["ctx"].agent_run_store.by_qa(result.json()["qa_id"]).snapshot or {}).get("evidence")
    else:
        assert qa.json()["status"] == "completed" and calls
        if mode == "empty":
            assert not f["state"]["calls"]
        else:
            assert ("天河测试站" in qa.text) == ("站点" not in arguments.values())
