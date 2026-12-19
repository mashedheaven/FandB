"""Glass Protocol v1 - shared constants and pure helpers.

The hub talks to any head-worn display (web simulator, WebXR headset, a native visionOS /
Android XR / Meta / Vuzix / RealWear app, or a phone relaying to tethered glasses) over
one JSON-over-WebSocket contract. The device stays a thin client: it renders cards,
reads cup labels and station markers with its camera, and sends inputs. All scheduling
and verification logic lives in the hub, so a new device needs no kitchen logic.

Machine-readable markers (printed QR codes, readable by phone/glasses cameras and by
the Shape Detection API ``BarcodeDetector`` where available):

* station marker:  ``KH:S:<station>``           e.g. ``KH:S:sealer``
* cup label:       ``KH:C:<order code>-<unit>``  e.g. ``KH:C:023-2`` (printed on the cup sticker)

See docs/ar-glasses.md for the full message schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

PROTOCOL_VERSION = 1
STATION_PREFIX = "KH:S:"
CUP_PREFIX = "KH:C:"

VERIFY_WINDOW_SEC = 12.0      # a cup sighting counts for this long (virtual seconds)

# Steps where the *labelled serving cup* is in the worker's hands, so the camera check
# applies. Shaking/blending happens in an unlabelled shaker cup and is not verified.
CUP_VERIFY_TYPES = frozenset({"add_toppings", "build_drink", "pour_cup", "seal_cup", "dome_lid", "add_cheese_foam"})

STATION_NAMES = {
    # bubble tea
    "prep": "Prep (pearls / tea)", "tea_bar": "Tea bar", "toppings": "Toppings", "sealer": "Sealer",
    "pack": "Hand-off", "pos": "Counter / label printer",
    # burger QSR
    "grill": "Grill", "fry": "Fryer", "assembly": "Assembly", "drinks": "Drinks",
}


def station_payload(station: str) -> str:
    return f"{STATION_PREFIX}{station}"


def cup_payload(code: str) -> str:
    return f"{CUP_PREFIX}{code}"


@dataclass(frozen=True)
class Marker:
    kind: str      # "station" | "cup" | "unknown"
    value: str


def parse_payload(text: str) -> Marker:
    """Decode a scanned QR / barcode payload."""
    t = (text or "").strip()
    if t.startswith(STATION_PREFIX):
        return Marker("station", t[len(STATION_PREFIX):])
    if t.startswith(CUP_PREFIX):
        return Marker("cup", t[len(CUP_PREFIX):])
    return Marker("unknown", t)


def verify_cup(expected: Optional[str], seen: Optional[str], seen_at: Optional[float], now: float,
               window: float = VERIFY_WINDOW_SEC) -> str:
    """Poka-yoke check before a cup step is marked done.

    Returns ``"match"`` (the camera saw the right cup recently), ``"mismatch"`` (it saw a
    *different* cup - likely the wrong drink), ``"unseen"`` (no recent sighting: allowed,
    but counted as unverified) or ``"n/a"`` (task isn't tied to a cup).
    """
    if not expected:
        return "n/a"
    if not seen or seen_at is None or now - seen_at > window:
        return "unseen"
    return "match" if seen == expected else "mismatch"
