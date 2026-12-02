"""Bounded knowledge retrieval and media delivery primitives.

This module deliberately does not know about the assistant classifier or
conversation store.  It gives those higher-level paths one small boundary:
Codex may ask for a query, while the harness owns the tenant, agent version,
knowledge-base allow-list, result limits, and media authorization.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from aiops_diagnostics.common.bounded_http import (
    JSON_CONTENT_TYPE,
    TRANSPORT_FAILURES,
    ErrorMapping,
    HttpFailure,
    RequestSpec,
    bearer_auth_header,
    join_url,
    json_body,
    open_response,
    parse_data_key_envelope,
    quote_segment,
    read_body,
    request_json,
    retry_delay,
    tenant_id_header,
)
from aiops_diagnostics.common.endpoint_policy import is_loopback_host
from aiops_diagnostics.common.redaction import redact_text

# 保留既有导入路径，包括已被调用方使用的媒体辅助函数。
from aiops_diagnostics.knowledge.media_delivery import (  # noqa: F401
    _URL_PATTERN,
    _VIDEO_PATH_SHAPES,
    ALLOWED_IMAGE_TYPES,
    ALLOWED_MEDIA_TYPES,
    ALLOWED_VIDEO_TYPES,
    EXTERNAL_VIDEO_HOSTS,
    VIDEO_MEDIA_RETRY,
    KnowledgeSearchUnavailable,
    MediaAccessDenied,
    MediaGrant,
    MediaNotFound,
    MediaProxy,
    MediaRangeError,
    MediaResource,
    MediaResourceSigner,
    MediaResponse,
    _accepts_range,
    _addresses_one_video,
    _external_video_link,
    _image_mime,
    _is_video_name,
    _raise_for_media_error_body,
    _ranged_response,
    _sniff_media_mime,
    _split_resource_id,
    _video_mime,
    media_response,
    parse_byte_range,
    read_media_response,
)
from aiops_diagnostics.knowledge.tenant_scope import knowledge_tenant

KNOWLEDGE_SEARCH_TOOL = "knowledge_search"


class RetrievalStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    LIMITED = "limited"


class KnowledgeSearchClient(Protocol):
    def search(self, knowledge_base_ids: tuple[str, ...], question: str, top_k: int) -> Any: ...


@dataclass(frozen=True, slots=True)
class RetrievedMedia:
    resource: MediaResource


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    reference_id: str
    content: str
    title: str | None
    score: float | None
    media: tuple[RetrievedMedia, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "reference_id": self.reference_id,
            "content": self.content,
            "title": self.title,
            "score": self.score,
            "media": [item.resource.to_dict() for item in self.media],
        }


@dataclass(frozen=True, slots=True)
class KnowledgeSearchResult:
    status: RetrievalStatus
    chunks: tuple[RetrievedChunk, ...]
    calls_used: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "retrieval_status": self.status.value,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "calls_used": self.calls_used,
        }


class KnowledgeSearchGuard:
    """The only surface a Codex-facing customer agent should call."""

    def __init__(
        self,
        client: KnowledgeSearchClient,
        *,
        tenant_id: str,
        agent_version: str,
        knowledge_base_ids: Sequence[str],
        media_signer: MediaResourceSigner,
        session_id: str | None = None,
        max_results: int = 5,
        max_calls: int = 2,
    ):
        if not tenant_id.strip() or not agent_version.strip():
            raise ValueError("tenant_id and agent_version are required")
        ids = tuple(dict.fromkeys(item.strip() for item in knowledge_base_ids if item and item.strip()))
        if not ids:
            raise ValueError("at least one knowledge base is required")
        if not 1 <= max_results <= 20 or not 1 <= max_calls <= 2:
            raise ValueError("knowledge search limits are out of range")
        self._client = client
        self._tenant_id = tenant_id
        self._agent_version = agent_version
        self._knowledge_base_ids = ids
        self._media_signer = media_signer
        self._session_id = session_id
        self._max_results = max_results
        self._max_calls = max_calls
        self.calls_used = 0

    @property
    def knowledge_base_ids(self) -> tuple[str, ...]:
        return self._knowledge_base_ids

    def search(self, query: str) -> KnowledgeSearchResult:
        query = (query or "").strip()
        if not query:
            raise ValueError("knowledge search query must not be empty")
        if self.calls_used >= self._max_calls:
            return KnowledgeSearchResult(RetrievalStatus.LIMITED, (), self.calls_used)
        self.calls_used += 1
        try:
            raw = self._client.search(self._knowledge_base_ids, query, self._max_results)
            chunks = normalize_search_response(
                raw,
                tenant_id=self._tenant_id,
                agent_version=self._agent_version,
                session_id=self._session_id,
                knowledge_base_ids=self._knowledge_base_ids,
                media_signer=self._media_signer,
                max_results=self._max_results,
            )
        except KnowledgeSearchUnavailable:
            return KnowledgeSearchResult(RetrievalStatus.UNAVAILABLE, (), self.calls_used)
        return KnowledgeSearchResult(
            RetrievalStatus.FOUND if chunks else RetrievalStatus.NOT_FOUND,
            tuple(chunks),
            self.calls_used,
        )


class KbServiceClient:
    """Small stdlib HTTP client for the existing kb-service search contract."""

    def __init__(
        self,
        base_url: str,
        *,
        tenant_id: str,
        service_token: str = "",
        timeout: float = 10,
        environment: str = "",
    ):
        parsed = urllib.parse.urlsplit(base_url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("kb-service base URL must be an absolute URL without query or fragment")
        # 这个请求带 `service_token` 进 Authorization：与 provider 同一条规则。
        if parsed.scheme == "http" and not is_loopback_host(parsed.hostname):
            raise ValueError("kb-service base URL must use HTTPS unless it is a loopback address")
        if not 0.5 <= timeout <= 60:
            raise ValueError("kb-service timeout must be between 0.5 and 60 seconds")
        if not tenant_id.strip():
            raise ValueError("tenant_id is required")
        self.base_url = base_url.rstrip("/")
        self.tenant_id = tenant_id
        self.environment = environment
        self.service_token = service_token.strip()
        self.timeout = timeout

    def for_tenant(self, tenant_id: str) -> KbServiceClient:
        """A copy bound to another tenant header (same base/token/timeout).

        The runtime builds one client per gateway process but the customer QA
        path serves multiple tenants; each job rebinds before searching.
        """
        return KbServiceClient(
            self.base_url,
            tenant_id=tenant_id,
            environment=self.environment,
            service_token=self.service_token,
            timeout=self.timeout,
        )

    def list_knowledge_bases(self) -> list[dict[str, Any]]:
        """The datasets this client's tenant owns, for an operator to pick from.

        Reads kb-service's own tenant-scoped listing
        (``GET /kb/knowledge-bases``) rather than RAGFlow directly: the tenant
        header is what makes the answer "yours" instead of "everybody's", and
        the same header already scopes search and media. An unknown tenant gets
        an empty list (kb-service auto-provisions nothing on a read), which is
        the honest answer — not an error the UI would have to explain.

        Shape is normalized to just what a picker needs. The upstream row is
        large (parser config, embedding model, timestamps) and none of it helps
        someone decide whether to tick a box.
        """
        url = join_url(self.base_url, "/kb/knowledge-bases")
        headers = {**tenant_id_header(knowledge_tenant(self.tenant_id, self.environment))}
        if self.service_token:
            headers["Authorization"] = bearer_auth_header(self.service_token)
        payload = request_json(
            RequestSpec(url=url, method="GET", headers=headers, timeout=self.timeout),
            mapping=self._error_mapping(),
            envelope=parse_data_key_envelope,
        )
        rows = payload if isinstance(payload, list) else (payload or {}).get("data", [])
        if not isinstance(rows, list):
            raise KnowledgeSearchUnavailable("kb-service returned invalid knowledge bases")
        result: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            kb_id = str(row.get("id") or "")
            if not kb_id:
                continue
            result.append(
                {
                    "knowledge_base_id": kb_id,
                    "name": str(row.get("name") or ""),
                    "document_count": int(row.get("document_count") or 0),
                    "chunk_count": int(row.get("chunk_count") or 0),
                }
            )
        return result

    def create_knowledge_base(self, name: str, description: str = "") -> dict[str, Any]:
        """在这个租户的空间里建一个**空**库。

        为什么开通需要这个：客户端 Chatflow 的知识选择节点要求至少一个库（发布契约
        `selected_libraries` 是 1..20），而新客户的空间里什么都没有。
        拿别的客户的库填上去是数据事故；建一个空库、让客服老实说“暂无资料”才是要的行为。

        幂等不在这一层：调用方先按名字列表匹配，命中就复用（`prepare.customer_knowledge_base`）。
        """
        if not name.strip() or len(name) > 128:
            raise ValueError("knowledge base name is required")
        url = join_url(self.base_url, "/kb/knowledge-bases")
        headers = {
            "Content-Type": JSON_CONTENT_TYPE,
            **tenant_id_header(knowledge_tenant(self.tenant_id, self.environment)),
        }
        if self.service_token:
            headers["Authorization"] = bearer_auth_header(self.service_token)
        payload = request_json(
            RequestSpec(
                url=url,
                method="POST",
                headers=headers,
                body=json_body({"name": name, "description": description}),
                timeout=self.timeout,
            ),
            mapping=self._error_mapping(),
            envelope=parse_data_key_envelope,
        )
        row = payload if isinstance(payload, Mapping) else {}
        return dict(row)

    def search(self, knowledge_base_ids: tuple[str, ...], question: str, top_k: int) -> list[dict[str, Any]]:
        if not knowledge_base_ids:
            return []
        merged: list[dict[str, Any]] = []
        for kb_id in knowledge_base_ids:
            url = join_url(self.base_url, f"/kb/knowledge-bases/{quote_segment(kb_id)}/search")
            headers = {
                "Content-Type": JSON_CONTENT_TYPE,
                **tenant_id_header(knowledge_tenant(self.tenant_id, self.environment)),
            }
            if self.service_token:
                headers["Authorization"] = bearer_auth_header(self.service_token)
            payload = request_json(
                RequestSpec(
                    url=url,
                    method="POST",
                    headers=headers,
                    body=json_body({"question": question, "top_k": top_k}),
                    timeout=self.timeout,
                ),
                mapping=self._error_mapping(),
                envelope=parse_data_key_envelope,
            )
            if not isinstance(payload, (dict, list)):
                raise KnowledgeSearchUnavailable("kb-service returned an invalid response")
            chunks = payload.get("chunks", []) if isinstance(payload, dict) else payload
            if not isinstance(chunks, list):
                raise KnowledgeSearchUnavailable("kb-service returned invalid chunks")
            for chunk in chunks:
                if isinstance(chunk, dict):
                    merged.append({**chunk, "knowledge_base_id": kb_id})
        return merged

    def fetch_media(
        self, grant: MediaGrant, *, range_header: str | None = None, include_response=False, max_bytes=None
    ) -> bytes | MediaResponse:
        """Fetch the media bytes a signed grant refers to (#168 media plane).

        Image grants carry the RAGFlow ``image_id`` as ``backend_id`` and go
        through the kb-service image passthrough
        (``GET /kb/documents/images/{image_id}``); video grants carry the
        document id and go through the existing document download endpoint.
        Both are tenant-scoped by the ``tenant-id`` header. A missing blob is
        ``MediaNotFound`` (404); a transport failure is
        ``KnowledgeSearchUnavailable`` so the API layer can map it to 503.

        ``range_header`` (when the caller serves a Range request) is passed
        through to kb-service, so a video seek fetches only the requested
        bytes instead of buffering the whole object per request.
        """
        if grant.kind == "image":
            path = f"/kb/documents/images/{quote_segment(grant.backend_id)}"
        else:
            path = (
                f"/kb/knowledge-bases/{quote_segment(grant.knowledge_base_id)}"
                f"/documents/{quote_segment(grant.document_id)}/download"
            )
        headers = tenant_id_header(knowledge_tenant(self.tenant_id, self.environment))
        if range_header:
            # Single-range only; parse_byte_range rejects the multi-range form
            # before we reach here, so replaying the header upstream is safe.
            headers["Range"] = range_header
        if self.service_token:
            headers["Authorization"] = bearer_auth_header(self.service_token)
        spec = RequestSpec(
            url=join_url(self.base_url, path),
            method="GET",
            headers=headers,
            timeout=self.timeout,
        )

        # Media is raw bytes, not JSON: this site drives the skeleton's
        # open_response/read_body primitives directly and keeps its own status
        # semantics (404 is a missing blob, not an auth/invalid-body case).
        # The capture set is the skeleton's shared one plus ValueError, which
        # the previous hand-rolled tuple also listed.
        def fetch_once() -> bytes | MediaResponse:
            try:
                with open_response(spec) as response:
                    if response.status == 404:
                        raise MediaNotFound(grant.backend_id)
                    if include_response:
                        received = read_media_response(response, max_bytes=max_bytes)
                        _raise_for_media_error_body(received.body)
                        return received
                    body = read_body(response)
                    _raise_for_media_error_body(body)
                    return body
            except MediaNotFound:
                raise
            except urllib.error.HTTPError as exc:
                if include_response and exc.code == 416:
                    return MediaResponse(416, {"Content-Range": exc.headers.get("Content-Range", "")}, b"")
                if exc.code == 404:
                    raise MediaNotFound(grant.backend_id) from exc
                raise KnowledgeSearchUnavailable("kb-service media fetch failed") from exc
            except TRANSPORT_FAILURES + (ValueError,) as exc:
                raise KnowledgeSearchUnavailable("kb-service media fetch unavailable") from exc

        # RAGFlow can briefly report an existing video document as code=102
        # while its document index settles. Retry only that video-not-found
        # signal; real missing media still ends as 404 after the budget is
        # exhausted.
        #
        # The backoff is declared rather than hand-rolled: this used to be a
        # second, divergent implementation (``0.25 * 2**attempt``, no jitter).
        # The numbers are preserved exactly -- base 0.25s, five naps
        # (0.25/0.5/1/2/4), no jitter -- so the production behaviour of the
        # video failure path is unchanged. Only the implementation is now the
        # skeleton's single one. The cap is inert here (the largest delay is
        # 4s, well under it) but declared so the policy is self-describing.
        policy = VIDEO_MEDIA_RETRY
        attempts = policy.attempts if grant.kind == "video" else 1
        for attempt in range(attempts):
            try:
                return fetch_once()
            except MediaNotFound:
                if attempt + 1 == attempts:
                    raise
                time.sleep(retry_delay(attempt, policy=policy))
        raise AssertionError("media fetch retry loop did not return")

    def _error_mapping(self) -> ErrorMapping:
        """Both kb-service sites collapse every failure onto one message.

        The original client caught one flat exception tuple and raised
        ``KnowledgeSearchUnavailable`` for all of it; the envelope-level
        ``invalid response`` case is the exception, which is why
        ``invalid_envelope`` reads differently from the rest.
        """

        def _unavailable(_failure: HttpFailure) -> Exception:
            return KnowledgeSearchUnavailable("kb-service search unavailable")

        def _invalid_body(_failure: HttpFailure) -> Exception:
            # A body that is not valid UTF-8/JSON was caught by the original
            # tuple (ValueError/UnicodeDecodeError) and reported as the same
            # "search unavailable"; keep that text on this path.
            return KnowledgeSearchUnavailable("kb-service search unavailable")

        def _invalid_envelope(_failure: HttpFailure) -> Exception:
            return KnowledgeSearchUnavailable("kb-service returned an invalid response")

        return ErrorMapping(
            auth_rejected=_unavailable,
            http_error=_unavailable,
            unavailable=_unavailable,
            invalid_body=_invalid_body,
            invalid_envelope=_invalid_envelope,
        )


def normalize_search_response(
    raw: Any,
    *,
    tenant_id: str,
    agent_version: str,
    session_id: str | None,
    knowledge_base_ids: tuple[str, ...],
    media_signer: MediaResourceSigner,
    max_results: int | None = None,
) -> list[RetrievedChunk]:
    if isinstance(raw, Mapping):
        raw = raw.get("data", raw)
        raw = raw.get("chunks", []) if isinstance(raw, Mapping) else raw
    if not isinstance(raw, list):
        return []
    allowed_kbs = set(knowledge_base_ids)
    result: list[RetrievedChunk] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        kb_id = str(item.get("knowledge_base_id") or item.get("dataset_id") or "")
        if not kb_id:
            kb_id = knowledge_base_ids[0] if len(knowledge_base_ids) == 1 else ""
        if kb_id not in allowed_kbs:
            continue
        content = item.get("content_with_weight") or item.get("content") or item.get("text")
        if not isinstance(content, str) or not content.strip():
            continue
        chunk_id = _first_string(item, "chunk_id", "id")
        document_id = _first_string(item, "doc_id", "document_id")
        reference_id = chunk_id or document_id
        if not reference_id or not document_id:
            continue
        title = _first_string(item, "docnm_kwd", "doc_name", "document_name", "name")
        score = _score(item.get("score", item.get("similarity")))
        media: list[RetrievedMedia] = []
        image_id = _first_string(item, "image_id", "img_id")
        image_mime = _image_mime(item, title) if image_id else None
        if image_id and image_mime:
            resource = media_signer.issue(
                tenant_id=tenant_id,
                agent_version=agent_version,
                session_id=session_id,
                knowledge_base_id=kb_id,
                document_id=document_id,
                chunk_id=chunk_id,
                backend_id=image_id,
                kind="image",
                mime_type=image_mime,
                title=title,
                reference_id=reference_id,
            )
            media.append(RetrievedMedia(resource))
        doc_type = str(item.get("doc_type_kwd") or item.get("doc_type") or "").lower()
        if doc_type == "video" or _is_video_name(title):
            video_mime = _video_mime(item, title)
            if video_mime:
                # A chunk that names a video AND links to one: the document is
                # our bytes, and the link is where the same material is
                # published. Both belong on the one block.
                external_url, _ = _external_video_link(content)
                resource = media_signer.issue(
                    tenant_id=tenant_id,
                    agent_version=agent_version,
                    session_id=session_id,
                    knowledge_base_id=kb_id,
                    document_id=document_id,
                    chunk_id=chunk_id,
                    backend_id=document_id,
                    kind="video",
                    mime_type=video_mime,
                    title=title,
                    reference_id=reference_id,
                    external_url=external_url,
                )
                media.append(RetrievedMedia(resource))
        elif doc_type not in {"image", "table"}:
            # A TEXT chunk that carries a link to a published video (#1035).
            #
            # This is the shape our own material actually arrives in: the
            # TRENDPOWER sheet is a Markdown table of "video title + YouTube
            # link", so its chunks are plain text, not video documents — and
            # before this branch they got no media at all, which is why the
            # links could never reach the frontend.
            #
            # `backend_id` is empty on purpose: we hold no bytes for this one,
            # so `issue` puts the external URL in `url` instead of minting a
            # signed path to the Markdown file that merely quoted the link.
            external_url, _ = _external_video_link(content)
            if external_url:
                resource = media_signer.issue(
                    tenant_id=tenant_id,
                    agent_version=agent_version,
                    session_id=session_id,
                    knowledge_base_id=kb_id,
                    document_id=document_id,
                    chunk_id=chunk_id,
                    backend_id="",
                    kind="video",
                    mime_type="video/mp4",
                    title=title,
                    reference_id=reference_id,
                    external_url=external_url,
                )
                media.append(RetrievedMedia(resource))
        result.append(
            RetrievedChunk(
                reference_id=reference_id,
                content=redact_text(content),
                title=title,
                score=score,
                media=tuple(media),
            )
        )
    result.sort(key=lambda chunk: chunk.score if chunk.score is not None else float("-inf"), reverse=True)
    return result if max_results is None else result[:max_results]


def _first_string(item: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _score(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
