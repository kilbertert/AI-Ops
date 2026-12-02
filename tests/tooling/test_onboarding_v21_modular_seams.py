"""锁定向导拆分后仍供调用方使用的入口和传输替换点。"""

import ast
from pathlib import Path
from unittest.mock import Mock

from aiops_diagnostics.onboarding import (
    wizard_host_steps,
    wizard_provision,
    wizard_target_seed,
    wizard_worker,
)


def test_existing_entry_points():
    assert issubclass(wizard_worker.PinnedCustomerHost, wizard_host_steps.PinnedCustomerHost)
    assert wizard_worker._step_customer_nginx is wizard_host_steps._step_customer_nginx
    for name in (
        "seed_target_gateway_db",
        "activate_environment_registry",
        "connect_consumer_plugin",
        "_build_environment_registry_doc",
        "_upsert_control_registry",
    ):
        assert getattr(wizard_provision, name) is getattr(wizard_target_seed, name)


def test_worker_supplies_current_transport_to_allowlist(monkeypatch, tmp_path):
    read, cp, execute = Mock(), Mock(), Mock()
    step = Mock(return_value={"ok": True})
    monkeypatch.setattr(wizard_worker, "_dev_host_read", read)
    monkeypatch.setattr(wizard_worker, "_dev_host_cp", cp)
    monkeypatch.setattr(wizard_host_steps, "_step_allowlist", step)

    result = wizard_worker._step_allowlist(tmp_path, "central", "192.0.2.1", exec_fn=execute)

    assert result == {"ok": True}
    step.assert_called_once_with(tmp_path, "central", "192.0.2.1", exec_fn=execute, read_fn=read, cp_fn=cp)


def test_seed_uses_gateway_stores_instead_of_sqlite_connections():
    tree = ast.parse(Path(wizard_target_seed.__file__).read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.ImportFrom)
        and node.module == "sqlite3"
        or isinstance(node, ast.Import)
        and any(alias.name == "sqlite3" for alias in node.names)
        for node in ast.walk(tree)
    )
