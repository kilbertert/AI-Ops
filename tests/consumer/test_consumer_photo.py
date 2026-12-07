"""原图片输入只绑定本人这一版，规范化后才发Dify。"""

import io
import json
import uuid

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat
from PIL import Image

from aiops_diagnostics.consumer.consumer_photo import normalize_photo
from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from consumer.test_consumer_chat_service import Client
from consumer.test_consumer_knowledge_flow import setup


def photo():
    out = io.BytesIO()
    image = Image.new("RGB", (48, 32), "red")
    exif = Image.Exif()
    exif[270] = "private note"
    image.save(out, format="JPEG", exif=exif)
    return out.getvalue()


class PhotoFlow(Client):
    env = None
    uploads = []
    readable = True
    recognized_text = "Startup failed."
    photo_id = str(uuid.uuid4())

    def upload_photo(self, **kwargs):
        self.uploads.append(kwargs)
        return self.photo_id

    def run(self, **kwargs):
        self.calls.append(kwargs)
        ids = [str(uuid.uuid4()) for _ in range(4)]
        kwargs["on_started"](*ids)
        has_image = bool(kwargs.get("photo_id"))
        if has_image:
            assert kwargs["photo_id"] == self.photo_id
        if has_image and not self.readable:
            return ChatflowReply(*ids, "图片中的提示不清晰，请重新拍摄清楚的错误提示。", {})
        query = f"{kwargs['query']} {self.recognized_text}" if has_image else kwargs["query"]
        r = self.env["client"].post(
            "/v1/internal/consumer-data/agent",
            json={"resource": "knowledge", "query": query, "knowledge_base_ids": ["kb-own"]},
            headers={"Authorization": "Bearer " + kwargs["inputs"]["data_grant"]},
        )
        assert r.status_code == 200, r.text
        return ChatflowReply(*ids, "按设备提示启动。", {})


def prepare(env, monkeypatch, tmp_path):
    runtime, kb, _ = setup(env, monkeypatch, tmp_path)
    doc = json.loads(env["bindings"].read_text())
    doc["bindings"][0]["photo_enabled"] = True
    env["bindings"].write_text(json.dumps(doc))
    PhotoFlow.env = env
    PhotoFlow.uploads = []
    PhotoFlow.readable = True
    PhotoFlow.recognized_text = "Startup failed."
    monkeypatch.setattr("aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", PhotoFlow)
    return runtime, kb


def upload(env, headers=HEADERS):
    return env["client"].post(
        "/v1/assistant/photos", headers={**headers, "Content-Type": "image/jpeg"}, content=photo()
    )


def ask(env, photo_id, headers=HEADERS, **extra):
    return env["client"].post(
        "/v1/assistant/questions",
        headers=headers,
        json={"question": "图片上的提示怎么办？", "photo_id": photo_id, **extra},
    )


def test_photo_normalization_strips_metadata_and_rejects_bad_inputs():
    clean = normalize_photo(photo(), "image/jpeg")
    with Image.open(io.BytesIO(clean)) as image:
        assert image.size == (48, 32) and not image.getexif()
    for raw, mime in [
        (b"<svg></svg>", "image/png"),
        (photo(), "text/html"),
        (b"0" * (4 * 1024 * 1024 + 1), "image/jpeg"),
    ]:
        with pytest.raises(ValueError):
            normalize_photo(raw, mime)


def test_native_photo_upload_and_input_are_unavailable_without_model_or_storage(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb = prepare(env, monkeypatch, tmp_path)
        result = upload(env)
        assert result.status_code == 404 and result.json()["error"]["code"] == "PHOTO_UNAVAILABLE"
        result = ask(env, "photo_" + "a" * 32)
        assert result.status_code == 400 and result.json()["error"]["code"] == "NATIVE_PHOTO_UNSUPPORTED"
        assert not kb.calls and not PhotoFlow.uploads
