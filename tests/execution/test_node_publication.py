"""节点发布使用真实版本/路由，保存与试用不改变正式指针。"""

import pytest

from aiops_diagnostics.execution import chat_execution, node_publication

APP = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.fixture
def publication(tmp_path, monkeypatch):
    from operations.test_operator_cpms import environment

    with environment(tmp_path, monkeypatch) as env:
        yield {**env, "context": env["ctx"]}


def publish(f, revision):
    return f["publish"](revision)


def test_operator_publication_uses_frozen_sop_and_generation(publication):
    f = publication
    first = f["route"]
    assert first.engine == "native" and "SOP_ONE" in first.agent_spec["system_prompt"]
    f["candidate"]["prompt"] = "VERSION_TWO"
    assert chat_execution.binding_for_key(f["settings"], first.key) == first
    second = publish(f, first.route_revision)
    assert (
        "VERSION_TWO" in second.agent_spec["system_prompt"] and second.route_revision > first.route_revision
    )
    assert publish(f, second.route_revision) == second


def test_native_publication_does_not_offer_a_node_executor_config(publication):
    f = publication
    route = f["route"]
    run = f["context"].agent_run_store.issue_native(
        scope=f["resolver"].current,
        order_no="",
        environment=route.environment,
        app_id=route.app_id,
        agent_id=route.agent_id,
        gateway_version="fixture",
        expected_agent_version="a" * 64,
        chat_binding=route.key,
        execution_manifest="{}",
        publication_app_id=route.app_id,
        route_revision=route.route_revision,
        operation="operator_agent",
    )
    f["context"].agent_run_store.bind_qa(run.run_id, "qa-historical")
    path = "/v1/internal/charging-status/execution-config/" + run.run_id
    for headers in ({}, {"Authorization": "Bearer old-node-token"}):
        response = f["client"].post(path, headers=headers, json={})
        assert response.status_code in {403, 404} and "manifest" not in response.json()


def test_late_publication_cannot_overwrite_retraction(publication):
    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    f = publication
    first = f["route"]
    f["candidate"]["prompt"] = "new draft"
    outcome = node_publication.publish(f["manager"], f["admin"], f["binding"], f["source"], f["target"])
    routes = ChatRouteBindingStore(f["db"])
    routes.retract(
        environment=first.environment, tenant_id=first.tenant_id, entry=first.entry, scenario=first.scenario
    )
    with pytest.raises(node_publication.NodeRouteConflict):
        node_publication.advance(f["context"], outcome, f["binding"], f["target"], first.route_revision)
    assert not routes.by_key(first.key).active


def test_republishing_unchanged_content_must_not_revive_a_retracted_version(publication):
    """撤回后对**同一份内容**再发一次，必须拒绝而不是把版本推回 active。

    2026-11-01 在 41 实测：撤回后点发布，冻结结果是 `unchanged`，而 `advance()` 只在
    `previous.active` 为真时才提前返回 —— 于是它走到底下的 `store.publish()`，把刚撤回的
    版本重新上线。撤回是显式决定，恢复也是；内容没变不构成恢复的理由。

    **必须用撤回后的 revision**：`retract()` 自己也会 +1，拿撤回前的 revision 去调会被
    更早的那条"revision 变了"拒绝 —— 那样测的是另一条守卫，这条缺口仍然漏着。
    """
    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    f = publication
    first = f["route"]
    routes = ChatRouteBindingStore(f["db"])
    retired = routes.retract(
        environment=first.environment, tenant_id=first.tenant_id, entry=first.entry, scenario=first.scenario
    )
    assert not routes.by_key(first.key).active

    # 内容一个字都没改：冻结结果必然是 unchanged。
    outcome = node_publication.publish(f["manager"], f["admin"], f["binding"], f["source"], f["target"])
    assert outcome.action == "unchanged"
    with pytest.raises(node_publication.NodeRouteConflict, match="retracted"):
        node_publication.advance(f["context"], outcome, f["binding"], f["target"], retired.revision)
    assert not routes.by_key(first.key).active, "撤回被一次无关的重复发布复活了"
