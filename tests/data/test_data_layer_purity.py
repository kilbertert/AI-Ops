"""共享读源的导入边界、时间窗口兼容入口与连接入口。"""

import ast
from datetime import timedelta
from importlib.util import resolve_name
from pathlib import Path
from unittest.mock import Mock

import pytest

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.data import time_window
from aiops_diagnostics.data.sources import MySQLSource, SourceError
from aiops_diagnostics.operator import device_offline

SRC = Path(__file__).resolve().parents[2] / "src"


def test_read_layers_do_not_import_their_consumers():
    for area in ("data", "operator", "health"):
        forbidden = {"consumer", "conversation", "knowledge"}
        if area == "data":
            forbidden.update(("operator", "dify", "gateway"))
        for path in (SRC / "aiops_diagnostics" / area).rglob("*.py"):
            package = ".".join(path.parent.relative_to(SRC).parts)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom):
                    base = resolve_name("." * node.level + (node.module or ""), package)
                    targets = [base, *(f"{base}.{alias.name}" for alias in node.names)]
                elif isinstance(node, ast.Import):
                    targets = [alias.name for alias in node.names]
                else:
                    continue
                for target in targets:
                    root, _, suffix = target.partition(".")
                    assert root != "aiops_diagnostics" or suffix.split(".")[0] not in forbidden, (
                        f"{path.relative_to(SRC)}:{node.lineno} → {target}"
                    )


def test_window_keeps_the_operator_entry_point_and_31_day_limit():
    assert device_offline.window is time_window.window
    end = "2026-02-01T00:00:00Z"
    lo, hi, now, _ = device_offline.window("2026-01-01T00:00:00Z", end, end, "UTC")
    assert hi == now and hi - lo == timedelta(days=31)
    with pytest.raises(ValueError, match="查询窗口须为过去31天以内的递增区间"):
        time_window.window("2025-12-31T23:59:59Z", end, end, "UTC")


def test_extracted_query_uses_the_sources_connection(monkeypatch):
    connect = Mock(side_effect=ConnectionError)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", connect)
    settings = Settings.from_env()
    settings.mysql.user = settings.mysql.password = "test"
    with pytest.raises(SourceError, match="MySQL 连接失败: ConnectionError"):
        MySQLSource(settings).aggregate_payment_split(None, "2026-01-01", "2026-02-01")
    connect.assert_called_once()
