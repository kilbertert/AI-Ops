"""知识库媒体的签名授权、外链筛选与 Range 响应。"""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import mimetypes
import re
import secrets
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from aiops_diagnostics.common.bounded_http import (
    RetryPolicy,
    read_body,
)
from aiops_diagnostics.common.scalar_rules import as_datetime, now_utc

ALLOWED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
ALLOWED_VIDEO_TYPES = frozenset({"video/mp4", "video/webm"})
ALLOWED_MEDIA_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES

#: Hosts whose video links we are willing to put in ``media.url`` (#1035).
#:
#: A URL found in a knowledge-base chunk is NOT automatically safe to hand to a
#: browser: the frontend renders it in a player, so anyone who can write a
#: document could otherwise make the server vouch for an arbitrary destination.
#: The allow-list is the whole gate; adding a host is a security decision that
#: names its reason, not a configuration value.
EXTERNAL_VIDEO_HOSTS: dict[str, str] = {
    "youtube.com": "youtube",
    "www.youtube.com": "youtube",
    "m.youtube.com": "youtube",
    "youtu.be": "youtube",
    "www.youtube-nocookie.com": "youtube",
}

#: First match wins; a chunk may quote several links and a video block carries
#: exactly one playback source.
_URL_PATTERN = re.compile(r"https?://[^\s<>\"'()\[\]{}，。；、）】」]+", re.IGNORECASE)

#: Which paths on an allow-listed host actually address ONE video (#1035, 真机).
#:
#: The host allow-list is not enough. The same document also links
#: ``https://www.youtube.com/@trendpowercharge`` — the CHANNEL page. Signing
#: that as a ``video`` block makes the frontend mount a player on a page that
#: has no single video to play, and the user sees a broken frame instead of a
#: video. 真机 2026-10-23: a query about "Platform Tutorials" returned two
#: channel links and they were both signed as video.
#:
#: ``youtu.be`` is the only host where a bare path IS the video id, so it needs
#: no path rule. Everything else must match one of the shapes below.
_VIDEO_PATH_SHAPES = {
    "www.youtube-nocookie.com": ("/embed/",),
    "youtube.com": ("/watch", "/shorts/", "/embed/", "/live/"),
    "www.youtube.com": ("/watch", "/shorts/", "/embed/", "/live/"),
    "m.youtube.com": ("/watch", "/shorts/", "/embed/", "/live/"),
    "youtu.be": ("/",),
}


def _addresses_one_video(host: str, path: str) -> bool:
    """Whether ``host`` + ``path`` names a single playable video.

    Deliberately NOT a general URL classifier: it only has to separate "this
    opens one video" from "this opens a channel / playlist / home page" for the
    hosts we vouch for. A shape we do not recognise is treated as NOT a video —
    false negatives cost a missing link, false positives cost a broken player
    that looks like our bug.
    """
    shapes = _VIDEO_PATH_SHAPES.get(host.lower())
    if not shapes:
        return False
    return any(path.startswith(shape) for shape in shapes)


#: The declared retry policy for a video media fetch. RAGFlow can briefly report
#: an existing video document as code=102 while its document index settles.
#: These numbers are the historical hand-rolled ones (``0.25 * 2**attempt``,
#: five naps, no jitter) expressed as a policy, so the behaviour is unchanged
#: while the backoff implementation is the skeleton's single one. It is
#: deliberately *not* the skeleton's default: a jittered 1s base would make the
#: video failure path wait roughly four times longer for no benefit, because
#: this retry waits on a settling index rather than on a shared upstream.
VIDEO_MEDIA_RETRY = RetryPolicy(
    max_retries=5,
    base_delay_seconds=0.25,
    max_delay_seconds=4.0,
    jitter_seconds=0.0,
)


class KnowledgeSearchUnavailable(RuntimeError):
    """The knowledge-base dependency could not provide a result."""


class MediaAccessDenied(ValueError):
    """A media resource is expired, revoked, or outside the caller scope."""


class MediaNotFound(FileNotFoundError):
    """The authorized media object is no longer available."""


class MediaRangeError(ValueError):
    """A Range header is malformed or cannot be served."""


def _raise_for_media_error_body(body: bytes) -> None:
    """Map RAGFlow's HTTP-200 JSON error envelope to media exceptions."""
    candidate = body.lstrip()
    if not candidate.startswith(b"{"):
        return
    try:
        payload = json.loads(candidate.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return
    if not isinstance(payload, dict) or "code" not in payload:
        return
    code = str(payload.get("code") or "")
    if code in {"", "0"}:
        return
    message = str(payload.get("message") or payload.get("msg") or "").strip()
    if code == "102" or "not found" in message.lower():
        raise MediaNotFound(message or "media not found")
    raise KnowledgeSearchUnavailable("kb-service returned a media error")


def _sniff_media_mime(body: bytes, declared: str) -> str:
    """Prefer the actual media signature over a stale document extension."""
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(body) >= 8 and body[4:8] == b"ftyp":
        return "video/mp4"
    return declared


@dataclass(frozen=True, slots=True)
class MediaGrant:
    resource_id: str
    tenant_id: str
    agent_version: str
    session_id: str | None
    knowledge_base_id: str
    document_id: str
    chunk_id: str | None
    backend_id: str
    kind: str
    mime_type: str
    title: str | None
    reference_id: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class MediaResource:
    resource_id: str
    #: Where the player should load this from. Two shapes, by design (ADR-0120):
    #:
    #: * a signed **same-origin path** — ``/v1/media/media_….sig`` — when we
    #:   hold the bytes;
    #: * an **absolute external URL** — ``https://youtu.be/…`` — when the chunk
    #:   quoted a link to a published video we do not host.
    #:
    #: The frontend already treats this field as "the video address": it runs
    #: ``parseYoutubeUrl(media.url)`` and picks an embedded player when that
    #: parses, a plain ``<video src>`` otherwise (APK ``app-service.js``,
    #: 2026-10-23). An earlier version of this change put the external link in
    #: a separate ``external_url`` field; that asked a finished frontend to
    #: change for no user-visible gain.
    url: str
    kind: str
    mime_type: str
    title: str | None
    reference_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "url": self.url,
            "kind": self.kind,
            "mime_type": self.mime_type,
            "title": self.title,
            "reference_id": self.reference_id,
        }


class MediaResourceSigner:
    """Issue random, short-lived resource IDs and verify their grants.

    Grants are intentionally kept behind this boundary; callers never see
    RAGFlow IDs or object-storage paths.  The in-memory registry is sufficient
    for the single-process gateway; a shared store is the follow-up when the
    media proxy is deployed with multiple workers.
    """

    def __init__(self, secret: str | bytes, *, base_path: str = "/v1/media", ttl_seconds: int = 600):
        if isinstance(secret, str):
            secret = secret.encode("utf-8")
        if not secret:
            raise ValueError("media signing secret is required")
        if not 60 <= ttl_seconds <= 3600:
            raise ValueError("media ttl must be between 60 and 3600 seconds")
        if not base_path.startswith("/") or "?" in base_path or "#" in base_path:
            raise ValueError("media base path must be an absolute path")
        self._secret = bytes(secret)
        self._base_path = base_path.rstrip("/")
        self._ttl = ttl_seconds
        self._grants: dict[str, MediaGrant] = {}
        self._invalidated: set[str] = set()

    def issue(
        self,
        *,
        tenant_id: str,
        agent_version: str,
        session_id: str | None,
        knowledge_base_id: str,
        document_id: str,
        chunk_id: str | None,
        backend_id: str,
        kind: str,
        mime_type: str,
        reference_id: str,
        title: str | None = None,
        external_url: str = "",
        now: datetime | None = None,
    ) -> MediaResource:
        if kind not in {"image", "video"}:
            raise ValueError("media kind must be image or video")
        if mime_type not in ALLOWED_MEDIA_TYPES:
            raise ValueError("media mime type is not allowed")
        if kind == "image" and mime_type not in ALLOWED_IMAGE_TYPES:
            raise ValueError("image mime type is not allowed")
        if kind == "video" and mime_type not in ALLOWED_VIDEO_TYPES:
            raise ValueError("video mime type is not allowed")
        fields = {
            "tenant_id": tenant_id,
            "agent_version": agent_version,
            "session_id": session_id,
            "knowledge_base_id": knowledge_base_id,
            "document_id": document_id,
            "chunk_id": chunk_id,
            "backend_id": backend_id,
            "kind": kind,
            "mime_type": mime_type,
            "title": title,
            "reference_id": reference_id,
        }
        if any(
            not isinstance(value, str) or not value.strip()
            for key, value in fields.items()
            if key not in {"session_id", "chunk_id", "title", "backend_id"}
        ):
            raise ValueError("media grant identifiers must be non-empty")
        issued_at = as_datetime(now) or now_utc()
        resource_id = "media_" + secrets.token_urlsafe(24)
        expires_at = issued_at + timedelta(seconds=self._ttl)
        self._grants[resource_id] = MediaGrant(
            resource_id=resource_id,
            expires_at=expires_at,
            **fields,
        )
        signature = hmac.new(self._secret, resource_id.encode("ascii"), hashlib.sha256).hexdigest()[:24]
        # An external link IS the address; the signed path only exists when we
        # hold the bytes. `backend_id` is empty for external-only resources,
        # which is what keeps a signed path from pointing at a document that
        # merely quoted the link (ADR-0120).
        url = external_url or f"{self._base_path}/{resource_id}.{signature}"
        return MediaResource(
            resource_id=resource_id,
            url=url,
            kind=kind,
            mime_type=mime_type,
            title=title,
            reference_id=reference_id,
        )

    def invalidate(self, resource_id: str) -> None:
        candidate = resource_id.rsplit("/", 1)[-1]
        bare_id = candidate.split(".", 1)[0]
        if not bare_id.startswith("media_"):
            raise MediaAccessDenied("media resource is not available")
        self._invalidated.add(bare_id)

    def verify(
        self,
        resource_id: str,
        *,
        tenant_id: str,
        agent_version: str,
        session_id: str | None = None,
        now: datetime | None = None,
        is_active: Callable[[MediaGrant], bool] | None = None,
    ) -> MediaGrant:
        bare_id, signature = _split_resource_id(resource_id)
        expected = hmac.new(self._secret, bare_id.encode("ascii"), hashlib.sha256).hexdigest()[:24]
        grant = self._grants.get(bare_id)
        current = as_datetime(now) or now_utc()
        if (
            grant is None
            or not hmac.compare_digest(signature, expected)
            or bare_id in self._invalidated
            or grant.expires_at <= current
            or grant.tenant_id != tenant_id
            or grant.agent_version != agent_version
            or (grant.session_id is not None and grant.session_id != session_id)
            or (is_active is not None and not is_active(grant))
        ):
            raise MediaAccessDenied("media resource is not available")
        return grant

    def verify_signed(
        self,
        signed_id: str,
        *,
        now: datetime | None = None,
        is_active: Callable[[MediaGrant], bool] | None = None,
    ) -> MediaGrant:
        """Verify by URL signature alone; the grant carries its own scope.

        Used by the /v1/media HTTP route where the browser cannot present a
        caller identity — the short-lived HMAC in the URL is the credential.
        Everything except caller-scope comparison is checked exactly as
        ``verify`` does: existence, signature, invalidation, TTL, and the
        optional liveness callback.
        """
        bare_id, signature = _split_resource_id(signed_id)
        expected = hmac.new(self._secret, bare_id.encode("ascii"), hashlib.sha256).hexdigest()[:24]
        grant = self._grants.get(bare_id)
        current = as_datetime(now) or now_utc()
        if (
            grant is None
            or not hmac.compare_digest(signature, expected)
            or bare_id in self._invalidated
            or grant.expires_at <= current
            or (is_active is not None and not is_active(grant))
        ):
            raise MediaAccessDenied("media resource is not available")
        return grant


@dataclass(frozen=True, slots=True)
class MediaResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes


def read_media_response(response, *, max_bytes=None):
    """保留上游范围语义；有界读取必须显式拒绝多读的溢出字节。"""
    length = response.headers.get("Content-Length")
    if max_bytes is not None and length is not None and int(length) > max_bytes:
        raise KnowledgeSearchUnavailable("media response too large")
    body = read_body(response, max_read_bytes=max_bytes)
    if max_bytes is not None and len(body) > max_bytes:
        raise KnowledgeSearchUnavailable("media response too large")
    return MediaResponse(
        response.status,
        {
            key: response.headers[key]
            for key in ("Content-Range", "Content-Length")
            if key in response.headers
        },
        body,
    )


def media_response(grant, fetched, requested):
    """显式HTTP结果只切一次；旧bytes fetcher继续使用原MediaProxy合同。"""
    body, code = fetched.body, fetched.status_code
    if not isinstance(body, bytes):
        raise KnowledgeSearchUnavailable("invalid media body")
    if fetched.headers.get("Content-Length") not in (None, str(len(body))):
        raise KnowledgeSearchUnavailable("incomplete media response")
    if code == 200:
        return MediaProxy._response_for(grant, body, requested)
    content_range = fetched.headers.get("Content-Range", "")
    partial = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
    if code == 206 and requested and partial:
        start, end, total = map(int, partial.groups())
        try:
            if (start, end) != parse_byte_range(requested, total) or len(body) != end - start + 1:
                raise ValueError()
        except ValueError as exc:
            raise KnowledgeSearchUnavailable("invalid partial media response") from exc
        return MediaResponse(
            206,
            {
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, no-store",
                "Content-Type": grant.mime_type,
                "Content-Disposition": "inline",
                "Content-Range": content_range,
                "Content-Length": str(len(body)),
            },
            body,
        )
    if code == 416 and requested and not body and re.fullmatch(r"bytes \*/\d+", content_range):
        return MediaResponse(
            416, {"Cache-Control": "no-store", "Content-Range": content_range, "Content-Length": "0"}, b""
        )
    raise KnowledgeSearchUnavailable("invalid media response status")


class MediaProxy:
    """Serve an authorized media blob with browser-compatible Range support.

    ``serve`` is the direct form (caller already authenticated, scope checked
    by the caller). ``serve_signed`` is the URL-signature form used by the
    ``/v1/media/{resource_id}.{signature}`` HTTP route: browsers load media
    via ``<img>``/``<video>`` tags that cannot attach Bearer headers, so the
    short-lived HMAC in the URL *is* the credential (#168 media protocol).
    Both re-check ``is_active`` so a disabled segment or unpublished agent
    version invalidates URLs before their TTL runs out.
    """

    def __init__(self, signer: MediaResourceSigner, fetch: Callable[[MediaGrant], bytes | MediaResponse]):
        self.signer = signer
        self.fetch = fetch

    @staticmethod
    def _response_for(grant: MediaGrant, body: bytes, range_header: str | None) -> MediaResponse:
        """Shared response shaping: 200 full, 206 slice, 416 rejected range."""
        common = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-store",
            "Content-Type": _sniff_media_mime(body, grant.mime_type),
            "Content-Disposition": "inline",
        }
        if not range_header:
            return MediaResponse(200, {**common, "Content-Length": str(len(body))}, body)
        try:
            start, end = parse_byte_range(range_header, len(body))
        except MediaRangeError:
            return MediaResponse(
                416,
                {**common, "Content-Range": f"bytes */{len(body)}", "Content-Length": "0"},
                b"",
            )
        chunk = body[start : end + 1]
        return MediaResponse(
            206,
            {
                **common,
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {start}-{end}/{len(body)}",
            },
            chunk,
        )

    def serve(
        self,
        resource_id: str,
        *,
        tenant_id: str,
        agent_version: str,
        session_id: str | None = None,
        range_header: str | None = None,
        is_active: Callable[[MediaGrant], bool] | None = None,
        now: datetime | None = None,
    ) -> MediaResponse:
        try:
            grant = self.signer.verify(
                resource_id,
                tenant_id=tenant_id,
                agent_version=agent_version,
                session_id=session_id,
                now=now,
                is_active=is_active,
            )
            body = self.fetch(grant)
        except MediaAccessDenied:
            return MediaResponse(403, {"Cache-Control": "no-store"}, b"")
        except (MediaNotFound, FileNotFoundError):
            return MediaResponse(404, {"Cache-Control": "no-store"}, b"")
        if isinstance(body, MediaResponse):
            return media_response(grant, body, range_header)
        if not isinstance(body, bytes):
            raise TypeError("media fetcher must return bytes or MediaResponse")
        return self._response_for(grant, body, range_header)

    def serve_signed(
        self,
        signed_id: str,
        *,
        range_header: str | None = None,
        is_active: Callable[[MediaGrant], bool] | None = None,
        now: datetime | None = None,
    ) -> MediaResponse:
        """Serve by the URL's HMAC signature alone (no caller scope in play).

        The signature authenticates the URL; the grant itself carries the
        tenant/agent-version/session scope and is re-validated here, including
        the ``is_active`` liveness check. Anything wrong is a uniform 403 —
        the same body the T1 tests expect, and no existence leak.
        """
        try:
            grant = self.signer.verify_signed(signed_id, now=now, is_active=is_active)
            # Range passthrough: a range-aware fetcher (kb-service client)
            # fetches only the requested bytes upstream; plain fetchers keep
            # the whole-object-then-slice behavior. The upstream 206 slice is
            # byte-identical to a local slice of the full object, so the
            # response shaping is the same either way.
            fetched = (
                self.fetch(grant, range_header=range_header)
                if _accepts_range(self.fetch)
                else self.fetch(grant)
            )
            # Fetch may outlive the signed URL or race an explicit invalidation.
            self.signer.verify_signed(signed_id, now=now)
            if isinstance(fetched, MediaResponse):
                return media_response(grant, fetched, range_header)
            if not isinstance(fetched, bytes):
                raise TypeError("media fetcher must return bytes or MediaResponse")
            if _accepts_range(self.fetch):
                # Some kb-service versions ignore Range and return the full
                # object. Detect that shape and slice locally; a range-aware
                # upstream still gets the lighter response path.
                if not range_header:
                    return self._response_for(grant, fetched, None)
                try:
                    start, end = parse_byte_range(range_header, len(fetched))
                except MediaRangeError:
                    return self._response_for(grant, fetched, range_header)
                if len(fetched) != end - start + 1:
                    return self._response_for(grant, fetched, range_header)
                return _ranged_response(grant, fetched, range_header)
            return self._response_for(grant, fetched, range_header)
        except MediaAccessDenied:
            return MediaResponse(403, {"Cache-Control": "no-store"}, b"")
        except (MediaNotFound, FileNotFoundError):
            return MediaResponse(404, {"Cache-Control": "no-store"}, b"")


def _accepts_range(fetch: Callable[..., bytes]) -> bool:
    """Whether a media fetcher supports the ``range_header`` keyword."""
    try:
        return "range_header" in inspect.signature(fetch).parameters
    except (TypeError, ValueError):
        return False


def _ranged_response(grant: MediaGrant, fetched: bytes, range_header: str | None) -> MediaResponse:
    """Shape the response for a range-passthrough fetch.

    With ``range_header`` the upstream already returned the slice, and its
    ``Content-Range`` total is unknown here — emit 206 with the slice length
    and a total-less Content-Range, which browsers accept alongside the
    upstream Accept-Ranges. Without a range the fetcher returned the whole
    object; plain 200.
    """
    common = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "Content-Type": _sniff_media_mime(fetched, grant.mime_type),
        "Content-Disposition": "inline",
    }
    if not range_header:
        return MediaResponse(200, {**common, "Content-Length": str(len(fetched))}, fetched)
    return MediaResponse(
        206,
        {**common, "Content-Length": str(len(fetched))},
        fetched,
    )


def parse_byte_range(value: str, total: int) -> tuple[int, int]:
    if total < 0 or not value.startswith("bytes=") or "," in value:
        raise MediaRangeError("only one bytes range is supported")
    spec = value.removeprefix("bytes=").strip()
    if "-" not in spec:
        raise MediaRangeError("invalid byte range")
    start_text, end_text = spec.split("-", 1)
    try:
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                raise MediaRangeError("invalid suffix range")
            start, end = max(total - suffix, 0), total - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else total - 1
            if start < 0 or end < start:
                raise MediaRangeError("invalid byte range")
            end = min(end, total - 1)
        if total == 0 or start >= total:
            raise MediaRangeError("range is outside the object")
    except (TypeError, ValueError) as exc:
        raise MediaRangeError("invalid byte range") from exc
    return start, end


def _split_resource_id(value: str) -> tuple[str, str]:
    candidate = value.rsplit("/", 1)[-1]
    if "." not in candidate:
        raise MediaAccessDenied("media resource is not available")
    bare, signature = candidate.rsplit(".", 1)
    # Format gate BEFORE any caller can encode()/compare_digest() the parts:
    # a public URL path may carry non-ASCII bytes (GET /v1/media/media_中文.sig
    # → UnicodeEncodeError, a non-ASCII signature → TypeError), which would
    # surface as a 500 instead of the uniform 403. Ids are always
    # "media_" + urlsafe-ascii + "." + 24 hex chars.
    if (
        not bare.startswith("media_")
        or not signature
        or not bare.isascii()
        or not signature.isascii()
        or len(bare) > 128
        or len(signature) > 64
    ):
        raise MediaAccessDenied("media resource is not available")
    return bare, signature


def _external_video_link(content: str) -> tuple[str, str]:
    """The first allow-listed video link in ``content``, with its player.

    Returns ``("", "")`` when there is none — the normal case. Never raises: a
    chunk is arbitrary text from a document someone uploaded, and a bad URL in
    it must degrade to "no external link", not fail the whole retrieval.

    The host check is on the PARSED hostname, not on a substring of the URL: a
    ``startswith("https://youtube.com")`` test would accept
    ``https://youtube.com.evil.example/…``, which is exactly the mistake this
    guard exists to prevent.
    """
    for match in _URL_PATTERN.finditer(content or ""):
        candidate = match.group(0)
        try:
            parts = urllib.parse.urlsplit(candidate)
        except ValueError:
            continue
        if parts.scheme != "https" or parts.username or parts.password:
            continue
        host = (parts.hostname or "").lower()
        embed = EXTERNAL_VIDEO_HOSTS.get(host)
        # Host AND path: a channel page on an allow-listed host is still not a
        # video. See `_addresses_one_video`.
        if embed and _addresses_one_video(host, parts.path or ""):
            return candidate, embed
    return "", ""


def _is_video_name(value: str | None) -> bool:
    if not value:
        return False
    return value.lower().rsplit("?", 1)[0].endswith((".mp4", ".webm"))


def _image_mime(item: Mapping[str, Any], title: str | None) -> str | None:
    value = str(item.get("mime_type") or item.get("content_type") or "").lower()
    if value:
        return value if value in ALLOWED_IMAGE_TYPES else None
    guessed = mimetypes.guess_type(title or "")[0]
    # RAGFlow image2id stores embedded figures as JPEG; title names the parent document.
    return guessed if guessed in ALLOWED_IMAGE_TYPES else "image/jpeg"


def _video_mime(item: Mapping[str, Any], title: str | None) -> str | None:
    value = str(item.get("mime_type") or item.get("content_type") or "").lower()
    if value:
        return value if value in ALLOWED_VIDEO_TYPES else None
    guessed = mimetypes.guess_type(title or "")[0]
    return guessed if guessed in ALLOWED_VIDEO_TYPES else "video/mp4"
