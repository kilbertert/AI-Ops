"""受管发布入口端到端：临时 Gateway 库、公司身份夹具、真实同源桥。"""

import pytest
from operations.test_operator_cpms import APP
from operations.test_operator_cpms import operator as operator

from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES
from aiops_diagnostics.onboarding import self_service_identity as auth
from dify.test_dify_console_publish import APP_ID
from dify.test_dify_console_publish import bridge as bridge
from dify.test_dify_console_publish import upstream as upstream
from dify.test_dual_entry_bridge import _manage
from dify.test_remote_app_management import _exec_bundle, _seed_remote_host_dirs

PATH = "/v1/dify/management/shortcuts"
HEADERS = {"Authorization": "Bearer machine", "X-AIOps-Console-Session": "session"}
SAVE = {"code": "help", "intent": "knowledge", "labels": {"zh": "帮助"}}


@pytest.fixture
def managed(operator, monkeypatch):
    ctx = operator["ctx"]
    ctx.settings.operator_profiles_file = "enabled"
    ctx.settings.dify_publish_api_key = "machine"
    caller = auth.ManagerIdentity("U", "TENANT-A", False, "fixture")

    def identity(_, token):
        if token != "session":
            raise auth.SetupRefused("SETUP_IDENTITY_MISMATCH")
        return caller

    monkeypatch.setattr(auth, "identity", identity)
    ctx.self_service.store.register(
        app_id=APP,
        tenant_id=caller.tenant_id,
        workspace_id="workspace",
        agent_name="operator",
        profile_id="default",
        actor="fixture",
        entry="operator",
    )

    def post(path="", **body):
        return operator["client"].post(PATH + path, json={"app_id": APP, **body}, headers=HEADERS)

    return post, ctx


def test_all_languages_behaviors_and_lifecycle(managed):
    post, _ = managed
    texts = {lang: "帮助-" + lang for lang in SUPPORTED_LANGUAGES}
    order = post("/save", **{**SAVE, "intent": "order_issue"}, requires_order=True).json()["shortcut"]
    assert order["requires_order"] and order["created_by"] == "U"
    banner = post(
        "/save",
        **{**SAVE, "code": "page"},
        kind="banner",
        jump_path="/reports",
        image_url="https://localhost/a",
    ).json()["shortcut"]
    assert (banner["kind"], banner["jump_path"], banner["image_url"]) == (
        "banner",
        "/reports",
        "https://localhost/a",
    )
    row = post(
        "/save", **{**SAVE, "code": "prompt", "labels": texts}, question_templates=texts, descriptions=texts
    ).json()["shortcut"]
    listing = post().json()
    assert listing["supported_languages"] == list(SUPPORTED_LANGUAGES)
    assert (
        listing["tenant_id"] == "TENANT-A"
        and listing["business_entry"] == "operator"
        and not listing["remote_managed"]
    )
    assert row in listing["shortcuts"] and all(
        row[key] == texts for key in ("labels", "descriptions", "question_templates")
    )
    sid = row["shortcut_id"]

    def act(verb, rev, **extra):
        return post("/action", action=verb, shortcut_id=sid, expected_revision=rev, **extra)

    updated = post(
        "/save", shortcut_id=sid, expected_revision=1, intent="knowledge", labels={"zh": "新版"}
    ).json()["shortcut"]
    assert updated["revision"] == 2 and updated["descriptions"] == texts
    assert act("publish", 1).status_code == 409
    assert act("publish", 2).json()["version"]["published_by"] == "U"
    assert act("fork_draft", 3).json()["shortcut"]["status"] == "draft"
    assert act("publish", 4).json()["version"]["version_no"] == 2
    assert act("rollback", 5, version_no=1).json()["version"]["version_no"] == 3
    revision = next(i for i in post().json()["shortcuts"] if i["shortcut_id"] == sid)["revision"]
    assert act("disable", revision).json()["shortcut"]["status"] == "disabled"
    for action, status in (("restore", "published"), ("suppress", "disabled"), ("restore", "published")):
        assert post("/action", action=action, code="prompt").json()["shortcut"]["status"] == status
    assert (
        post("/action", action="delete", shortcut_id=order["shortcut_id"], expected_revision=1).status_code
        == 200
    )
    assert order["shortcut_id"] not in [i["shortcut_id"] for i in post().json()["shortcuts"]]


def test_convert_jump_to_prompt_without_losing_localized_copy(managed):
    post, _ = managed
    row = post("/save", **SAVE, jump_path="/reports").json()["shortcut"]
    changed = post(
        "/save",
        shortcut_id=row["shortcut_id"],
        expected_revision=row["revision"],
        intent=row["intent"],
        labels=row["labels"],
        question_templates={"zh": "问问管家"},
        jump_path=None,
    )
    assert changed.json()["shortcut"]["jump_path"] is None
    assert changed.json()["shortcut"]["question_templates"] == {"zh": "问问管家"}


def test_bad_payload_scope_and_credentials(managed, operator):
    post, ctx = managed
    for fields in (
        {"jump_path": "//evil.com"},
        {"labels": {"zh": "是", "xx": "x"}},
        {"tenant_id": "other"},
        {"scope": "platform"},
    ):
        r = post("/save", **{**SAVE, **fields})
        assert r.status_code == 422 and r.headers["cache-control"] == "no-store"
    for hdr in ({}, {"Authorization": "Bearer machine"}):
        assert operator["client"].post(PATH, json={"app_id": APP}, headers=hdr).status_code == 403
    other = "native-consumer-other"
    for tenant, app_id in (("TENANT-A", other), ("TENANT-B", "native-consumer-foreign")):
        ctx.self_service.store.register(
            app_id=app_id,
            tenant_id=tenant,
            workspace_id="w",
            agent_name="c",
            entry="consumer",
            profile_id="",
            actor="f",
        )
    assert post(app_id="native-consumer-foreign").status_code == 403
    sid = post("/save", **SAVE).json()["shortcut"]["shortcut_id"]
    for path, data in (("/save", SAVE), ("/action", {"action": "delete"})):
        r = post(path, app_id=other, shortcut_id=sid, expected_revision=1, **data)
        assert r.status_code == 403 and r.headers["cache-control"] == "no-store"
    missing = post("/action", action="delete", shortcut_id="unknown", expected_revision=1)
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("env", ["edge-a", "edge-b", "edge-c"])
def test_remote_uses_customer_database(managed, tmp_path, monkeypatch, env):
    post, ctx = managed
    remote = _seed_remote_host_dirs(tmp_path / "edge", env=env)
    app_id = remote["op_app_id"]
    ctx.self_service.store.register(
        app_id=app_id,
        tenant_id=remote["tenant_id"],
        workspace_id="w",
        agent_name="r",
        profile_id="p",
        entry="operator",
        actor="f",
        environment=env,
    )
    caller = auth.ManagerIdentity("editor", remote["tenant_id"], False, "fixture", environment=env)
    monkeypatch.setattr(auth, "identity", lambda *_: caller)

    def run(environment, cmd, payload):
        assert (environment, cmd, payload["actor"]) == (env, "app-shortcuts", "editor")
        return _exec_bundle(remote, cmd, payload)

    monkeypatch.setattr(ctx, "remote_app_runner", run, raising=False)
    result = post("/save", app_id=app_id, **SAVE).json()
    assert result["remote_managed"] and result["environment"] == env
    row = result["shortcut"]
    assert post(app_id=app_id).json()["shortcuts"] == [row]
    assert (
        post(
            "/action", app_id=app_id, action="publish", shortcut_id=row["shortcut_id"], expected_revision=1
        ).json()["version"]["version_no"]
        == 1
    )
    assert (
        post(
            "/action", app_id=app_id, action="publish", shortcut_id=row["shortcut_id"], expected_revision=1
        ).status_code
        == 409
    )
    assert post("/save", app_id=app_id, **{**SAVE, "labels": {"xx": "wrong"}}).status_code == 422
    assert not ctx.shortcut_manager.store.list_all(remote["tenant_id"], "operator")


def test_shortcuts_cross_real_bridge(bridge, upstream):
    for action, path, fields in (
        ("shortcuts", "", {}),
        ("shortcut-save", "/save", {**SAVE, "requires_period": True}),
        (
            "shortcut-action",
            "/action",
            {"shortcut_action": "publish", "shortcut_id": "sc_1", "expected_revision": 1},
        ),
    ):
        body = {"app_id": APP_ID, **fields}
        _manage({"action": action, **body}, address=bridge)
        if action == "shortcut-action":
            body["action"] = body.pop("shortcut_action")
        assert [c["body"] for c in upstream.calls if c["path"] == PATH + path] == [body]
    for bad in (
        {"action": "shortcuts", "code": "injected"},
        {"action": "shortcut-save", **SAVE, "requires_period": "true"},
        {"action": "shortcut-save", **SAVE, "labels": {"zh": False}},
        {"action": "shortcut-save", **SAVE, "labels": {"zh": "a" * 501}},
        {
            "action": "shortcut-action",
            "shortcut_action": "delete",
            "shortcut_id": "sc_1",
            "expected_revision": True,
        },
        {"action": "status", "shortcut_action": "delete"},
    ):
        assert _manage({"app_id": APP_ID, **bad}, address=bridge)[0] == 400
