"""已完成试用的最终放行，以及旧代次撤回与新发布交错时的隔离。"""

import pytest
from consumer.test_consumer_publication import APP, publish
from consumer.test_managed_trial import HEADERS as TRIAL_HEADERS
from consumer.test_managed_trial import PATH, finish
from consumer.test_managed_trial import managed_trial as managed_trial

from aiops_diagnostics.execution.agent_runs import scope_to_json
from aiops_diagnostics.gateway.gateway_runtime import JobRegistration
from execution.test_app_runtime_node_entry import ORDER_A

WORKFLOW_ID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def live_trial(managed_trial):
    f = managed_trial
    assert publish(f.env).status_code == 200
    (route,) = f.routes.all()
    response = f.env["client"].post(
        PATH, headers=TRIAL_HEADERS, json={"app_id": APP, "question": "查询状态", "order_no": ORDER_A}
    )
    assert response.status_code == 202, response.text
    trial_id = response.json()["trial_id"]
    assert finish(f, trial_id)["status"] == "completed"
    result = {
        **f.env,
        "trial_id": trial_id,
        "url": PATH + "/result",
        "routes": f.routes,
        "route": route,
        "runtime": f.runtime,
        "scope": f.caller,
    }
    assert (
        f.env["client"]
        .post(result["url"], headers=TRIAL_HEADERS, json={"app_id": APP, "trial_id": trial_id})
        .status_code
        == 200
    )
    return result


def retract(f):
    route = f["route"]
    f["routes"].retract(
        environment=route.environment,
        tenant_id=route.tenant_id,
        entry=route.entry,
        scenario=route.scenario,
        expected_revision=route.revision,
    )
    f["runtime"].settle_retracted_runs(route=route)


@pytest.mark.parametrize(
    "change", ["ownership", "retract", "republish", "expiry", "missing_run", "snapshot", "during_auth"]
)
def test_successful_trial_readback_rechecks_release(live_trial, monkeypatch, change):
    f = live_trial
    route = f["route"]
    store = f["runtime"].agent_run_store
    run = store.by_qa(f["trial_id"])
    if change == "ownership":
        f["orders"].ownership[ORDER_A] = "OTHER"
    elif change == "retract":
        retract(f)
    elif change == "republish":
        f["routes"].publish(
            environment=route.environment,
            tenant_id=route.tenant_id,
            entry=route.entry,
            scenario=route.scenario,
            engine=route.engine,
            agent_id=route.agent_id,
            agent_version_no=route.agent_version_no,
            app_id=route.app_id,
            expected_revision=route.revision,
        )
    elif change == "during_auth":
        original = f["orders"].can_access

        def change_after_check(*args):
            result = original(*args)
            retract(f)
            return result

        monkeypatch.setattr(f["orders"], "can_access", change_after_check)
    else:
        sql = {
            "expiry": "UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00' WHERE run_id=?",
            "missing_run": "DELETE FROM agent_runs WHERE run_id=?",
            "snapshot": "UPDATE agent_runs SET snapshot_json=NULL WHERE run_id=?",
        }
        with store._connection(write=True) as db:
            db.execute(sql[change], (run.run_id,))
    result = f["client"].post(
        f["url"], headers=TRIAL_HEADERS, json={"app_id": APP, "trial_id": f["trial_id"]}
    )
    assert result.status_code in {403, 404, 410, 503} and "result" not in result.json()


@pytest.mark.parametrize("new_version", [1, 2])
def test_old_retraction_keeps_new_generation_chat_and_trial(live_trial, monkeypatch, new_version):
    f = live_trial
    runtime = f["runtime"]
    scope = f["scope"]
    old = f["route"]
    stops = []

    def issue(prefix, route, kind):
        run_id = prefix + "-" + kind
        runtime.dify_run_store.issue(
            run_id=run_id,
            qa_id=run_id,
            scope_fingerprint=scope.scope_fingerprint,
            scope_json=scope_to_json(scope),
            binding_key=route.key,
            order_no=ORDER_A,
            environment=route.environment,
            tenant_id=route.tenant_id,
            app_id=APP,
            workflow_id=WORKFLOW_ID,
            grant_id=run_id,
            agent_version_no=route.agent_version_no,
            kind=kind,
            route_revision=route.revision,
        )
        runtime.dify_run_store.bind_workflow(run_id, workflow_run_id=run_id, task_id=run_id)
        runtime._qa_registrations[run_id] = JobRegistration(interrupt=lambda: stops.append(run_id))

    for kind in ("chat", "trial"):
        issue("old", old, kind)
    original = runtime.settle_retracted_runs

    def publish_after_retract_commit(*, route):
        assert route == old
        assert not f["routes"].by_key(old.key).active
        new = f["routes"].publish(
            environment=old.environment,
            tenant_id=old.tenant_id,
            entry=old.entry,
            scenario=old.scenario,
            engine=old.engine,
            agent_id=old.agent_id,
            agent_version_no=new_version,
            app_id=APP,
            workflow_id=WORKFLOW_ID,
            workflow_key_ref=old.workflow_key_ref,
        )
        for kind in ("chat", "trial"):
            issue("new", new, kind)
        return original(route=route)

    monkeypatch.setattr(runtime, "settle_retracted_runs", publish_after_retract_commit)
    retract(f)
    assert sorted(stops) == ["old-chat", "old-trial"]
    for kind in ("chat", "trial"):
        assert runtime.dify_run_store.get("old-" + kind).state == "cancelled"
        assert runtime.dify_run_store.get("new-" + kind).state == "running"
    assert f["routes"].by_key(old.key).active
