"""调用方定位、球面距离与跨主机只读工具的位置头信封。"""

import base64
import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass

LONGITUDE_HEADER = "longitude"
LATITUDE_HEADER = "latitude"
CALLER_LOCATION_HEADER = "X-AI-Ops-Caller-Location"
MAX_COORDINATE_HEADER_CHARS = 32
MAX_LOCATION_ENVELOPE_BYTES = 512
STATUS_GRANTED = "granted"
STATUS_PERMISSION_NOT_GRANTED = "permission_not_granted"
STATUS_INVALID = "invalid"


def _coordinate_error(lon: float, lat: float) -> str:
    if any(isinstance(v, float) and not math.isfinite(v) for v in (lon, lat)):
        return "non_finite"
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        return "out_of_range"
    if lon == lat == 0:
        return "null_island"
    return ""


@dataclass(frozen=True, slots=True)
class CallerLocation:
    status: str
    longitude: float | None = None
    latitude: float | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str):
            raise ValueError("invalid location reason")
        if self.status == STATUS_GRANTED:
            for value in (self.longitude, self.latitude):
                if type(value) not in (int, float):
                    raise ValueError("invalid coordinate")
            if error := _coordinate_error(self.longitude, self.latitude):
                raise ValueError(error)
        elif self.status not in (STATUS_INVALID, STATUS_PERMISSION_NOT_GRANTED) or (
            self.longitude is not None or self.latitude is not None
        ):
            raise ValueError("invalid location state")

    @property
    def granted(self) -> bool:
        return self.status == STATUS_GRANTED and self.longitude is not None and self.latitude is not None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping) -> "CallerLocation":
        if (
            not isinstance(raw, Mapping)
            or "status" not in raw
            or raw.keys() - {"status", "longitude", "latitude", "reason"}
        ):
            raise ValueError("invalid location fields")
        return cls(**raw)


def parse_caller_location_headers(longitude: str | None, latitude: str | None) -> CallerLocation:
    raw_lon, raw_lat = longitude or "", latitude or ""
    if max(len(raw_lon), len(raw_lat)) > MAX_COORDINATE_HEADER_CHARS * 2:
        return CallerLocation(STATUS_INVALID, reason="too_long")
    lon, lat = raw_lon.strip(), raw_lat.strip()
    if not lon and not lat:
        return CallerLocation(STATUS_PERMISSION_NOT_GRANTED, reason="empty_headers")
    if not lon or not lat:
        return CallerLocation(STATUS_INVALID, reason="partial_coordinates")
    if max(len(lon), len(lat)) > MAX_COORDINATE_HEADER_CHARS:
        return CallerLocation(STATUS_INVALID, reason="too_long")
    if not (lon.isascii() and lat.isascii()) or "_" in lon or "_" in lat:
        return CallerLocation(STATUS_INVALID, reason="non_numeric")
    try:
        x, y = float(lon), float(lat)
    except ValueError:
        return CallerLocation(STATUS_INVALID, reason="non_numeric")
    if error := _coordinate_error(x, y):
        return CallerLocation(STATUS_INVALID, reason=error)
    return CallerLocation(STATUS_GRANTED, x, y)


def extract_caller_location(headers: Mapping[str, str]) -> CallerLocation:
    normalized = {key.lower(): value for key, value in headers.items()}
    return parse_caller_location_headers(normalized.get(LONGITUDE_HEADER), normalized.get(LATITUDE_HEADER))


def haversine_distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    a = math.sin(math.radians(lat2 - lat1) / 2) ** 2 + (
        math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0088 * math.asin(math.sqrt(max(0.0, min(1.0, a))))


def encode_caller_location_envelope(location: CallerLocation) -> str:
    payload = json.dumps({"v": 1, **location.to_dict()}, separators=(",", ":"), allow_nan=False)
    encoded = base64.urlsafe_b64encode(payload.encode("ascii"))
    if len(encoded) > MAX_LOCATION_ENVELOPE_BYTES:
        raise ValueError("location envelope too large")
    return encoded.decode("ascii")


def _unique_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate location envelope fields")
    return fields


def decode_caller_location_envelope(encoded: str | None) -> CallerLocation:
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_LOCATION_ENVELOPE_BYTES:
        raise ValueError("invalid location envelope length")
    payload = base64.b64decode(encoded, altchars=b"-_", validate=True)
    if base64.urlsafe_b64encode(payload).decode("ascii") != encoded:
        raise ValueError("invalid base64url location envelope")
    raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(raw, dict) or type(raw.get("v")) is not int or raw.pop("v") != 1:
        raise ValueError("unsupported location envelope version")
    return CallerLocation.from_dict(raw)
