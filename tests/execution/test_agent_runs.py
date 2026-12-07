"""试跑的诊断 ID 随签发落库，只有 Gateway 启动才能恢复中断的进程内运行。"""

from gateway.test_gateway_role_profiles import _settings

from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from execution.test_agent_run_records import _scope


def test_trial_issue_and_gateway_recovery(tmp_path):
    settings = _settings(tmp_path)
    store = AgentRunStore(settings.database_file)
    with store._connection(write=True) as db:
        db.execute("""CREATE TRIGGER require_trial_id BEFORE INSERT ON agent_runs
                    WHEN NEW.qa_id IS NULL BEGIN SELECT RAISE(ABORT, 'unbound trial'); END""")
    run = store.issue_native(
        scope=_scope(),
        order_no="ORDER-A",
        environment="env-a",
        app_id="app",
        agent_id="agent",
        gateway_version="1",
        expected_agent_version="trial",
        qa_id="trial-1",
    )
    with store._connection(write=True) as db:
        db.execute("DROP TRIGGER require_trial_id")
    assert AgentRunStore(store.path).by_qa("trial-1").state == "running"
    create_gateway_app(settings=settings)
    recovered = store.get(run.run_id)
    assert (recovered.state, recovered.reason) == ("failed", "gateway_restarted")
    with store._connection() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')").fetchone()[0]
            == 0
        )
