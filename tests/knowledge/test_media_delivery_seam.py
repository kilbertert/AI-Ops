from datetime import UTC, datetime, timedelta

import pytest

from aiops_diagnostics.common import scalar_rules, turn_metadata
from aiops_diagnostics.consumer import presentation
from aiops_diagnostics.conversation import conversation_store
from aiops_diagnostics.knowledge import knowledge_retrieval, media_delivery


def test_existing_imports_share_their_implementations():
    names = [
        "ALLOWED_IMAGE_TYPES",
        "ALLOWED_MEDIA_TYPES",
        "ALLOWED_VIDEO_TYPES",
        "EXTERNAL_VIDEO_HOSTS",
        "VIDEO_MEDIA_RETRY",
        "KnowledgeSearchUnavailable",
        "MediaAccessDenied",
        "MediaGrant",
        "MediaNotFound",
        "MediaProxy",
        "MediaRangeError",
        "MediaResource",
        "MediaResourceSigner",
        "MediaResponse",
        "media_response",
        "parse_byte_range",
        "read_media_response",
        "_URL_PATTERN",
        "_VIDEO_PATH_SHAPES",
        "_accepts_range",
        "_addresses_one_video",
        "_external_video_link",
        "_image_mime",
        "_is_video_name",
        "_raise_for_media_error_body",
        "_ranged_response",
        "_sniff_media_mime",
        "_split_resource_id",
        "_video_mime",
    ]
    for name in names:
        assert getattr(knowledge_retrieval, name) is getattr(media_delivery, name), name
    assert presentation.readable_time is scalar_rules.readable_time
    assert conversation_store.TurnCompletionMetadata is turn_metadata.TurnCompletionMetadata


def test_signed_media_url_expires_at_the_ttl_boundary():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    signer = knowledge_retrieval.MediaResourceSigner("test-secret", ttl_seconds=60)
    resource = signer.issue(
        tenant_id="tenant",
        agent_version="v1",
        session_id=None,
        knowledge_base_id="kb",
        document_id="doc",
        chunk_id=None,
        backend_id="image",
        kind="image",
        mime_type="image/jpeg",
        reference_id="ref",
        now=now,
    )
    assert (
        signer.verify_signed(resource.url, now=now + timedelta(seconds=59)).resource_id
        == resource.resource_id
    )
    with pytest.raises(media_delivery.MediaAccessDenied):
        signer.verify_signed(resource.url, now=now + timedelta(seconds=60))
    with pytest.raises(media_delivery.MediaAccessDenied):
        signer.verify_signed(resource.url + "0", now=now)


@pytest.mark.parametrize(
    ("header", "expected"), [("bytes=4-", (4, 4)), ("bytes=-9", (0, 4)), ("bytes=2-9", (2, 4))]
)
def test_ranges_stop_at_last_byte(header, expected):
    assert media_delivery.parse_byte_range(header, 5) == expected


@pytest.mark.parametrize(("header", "size"), [("bytes=5-", 5), ("bytes=-1", 0), ("bytes=0-1,3-4", 5)])
def test_unsatisfiable_or_multiple_ranges_raise_existing_error(header, size):
    with pytest.raises(knowledge_retrieval.MediaRangeError):
        media_delivery.parse_byte_range(header, size)
