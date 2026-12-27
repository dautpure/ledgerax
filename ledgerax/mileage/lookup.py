"""Find Dutch addresses and estimate distances without a paid map service.

Addresses come from the PDOK Locatieserver, the free public service of the
Dutch government on top of the official address register (BAG). It needs no
key. Only the address or position typed in on the screen is sent, never who
asked. It does not know roads, so the distance is an *estimate*: the straight
line times :data:`DETOUR`. The screen offers it as a suggestion to check,
never fills it in by itself.

Nothing here raises: when the service is off, slow or down, people type the
address and distance themselves. ``LEDGERAX_ADDRESS_LOOKUP=off`` disables it.
"""

from __future__ import annotations

import json
import logging
import math
import re
import urllib.request
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

BASE_URL = "https://api.pdok.nl/bzk/locatieserver/search/v3_1"
#: Seconds to wait; the screen works without an answer.
TIMEOUT = 3
#: Seconds an answer is remembered.
CACHE_SECONDS = 24 * 3600
#: Road kilometres per kilometre in a straight line, a usual average.
DETOUR = Decimal("1.3")
FIELDS = "weergavenaam,centroide_ll,woonplaatsnaam,postcode"
#: Everyday names of towns that the register lists under their formal name.
TOWN_NAMES = {"'s-gravenhage": "den haag", "'s-hertogenbosch": "den bosch"}
_POINT = re.compile(r"POINT\(([-\d.]+) ([-\d.]+)\)")


@dataclass(frozen=True)
class Place:
    """An address with its position.

    Attributes:
        label: Address as written in the register.
        lat: Latitude.
        lon: Longitude.
        city: Town.
        postcode: Postcode without a space.
    """

    label: str
    lat: float
    lon: float
    city: str = ""
    postcode: str = ""


def enabled() -> bool:
    """Whether addresses may be looked up.

    Returns:
        True unless ``LEDGERAX_ADDRESS_LOOKUP`` is ``off``.
    """
    return bool(settings.LEDGERAX_ADDRESS_LOOKUP == "pdok")


def _get(path: str, params: dict[str, Any]) -> list[Place]:
    """Ask the Locatieserver.

    Args:
        path: ``free`` (search) or ``reverse`` (by position).
        params: Query parameters.

    Returns:
        The places found; empty on any failure.
    """
    if not enabled():
        return []
    url = f"{BASE_URL}/{path}?{urlencode({**params, 'fl': FIELDS})}"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:  # noqa: S310 - fixed https host
            docs = json.load(resp)["response"]["docs"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # The URL holds an address, so only the kind of failure is logged.
        logger.warning("Address lookup failed: %s", type(exc).__name__)
        return []
    out = []
    for d in docs:
        point = _POINT.match(d.get("centroide_ll", ""))
        if point and d.get("weergavenaam"):
            out.append(
                Place(
                    d["weergavenaam"],
                    float(point[2]),
                    float(point[1]),
                    d.get("woonplaatsnaam", ""),
                    d.get("postcode", ""),
                )
            )
    return out


def search(text: str, rows: int = 6) -> list[Place]:
    """Find addresses that match what was typed.

    Args:
        text: At least three characters.
        rows: Most results to return.

    Returns:
        The best matches first.
    """
    text = " ".join(text.split())[:200]
    if len(text) < 3:
        return []
    key = f"pdok:{rows}:{text.lower().encode().hex()[:200]}"
    found: list[Place] | None = cache.get(key)
    if found is None:
        found = _get("free", {"q": text, "rows": rows, "fq": "type:adres"})
        if found:
            cache.set(key, found, CACHE_SECONDS)
    return found


def locate(address: str) -> Place | None:
    """Find the position of one address.

    The search always returns something that looks alike, so the answer only
    counts when its town or postcode is in the address: an address abroad
    must not turn into a Dutch one.

    Args:
        address: The address.

    Returns:
        The place, or None when it is not surely found.
    """
    text = address.lower()
    for place in search(address, rows=1):
        city = place.city.lower()
        if (city and (city in text or TOWN_NAMES.get(city, city) in text)) or (
            place.postcode and place.postcode.lower() in text.replace(" ", "")
        ):
            return place
    return None


def address_at(lat: float, lon: float) -> str:
    """The address nearest to a position, for "Use my location".

    Args:
        lat: Latitude.
        lon: Longitude.

    Returns:
        The address, or an empty string.
    """
    found = _get("reverse", {"lat": lat, "lon": lon, "rows": 1, "type": "adres"})
    return found[0].label if found else ""


def estimate_km(start: str, end: str) -> int | None:
    """Estimate the road distance between two Dutch addresses.

    Args:
        start: From address.
        end: To address.

    Returns:
        Whole kilometres, or None when an address is not found or they are the same place.
    """
    a = locate(start)
    b = locate(end) if a else None
    if a is None or b is None:
        return None
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b.lon - a.lon) / 2) ** 2
    )
    line = Decimal(str(2 * 6371 * math.asin(math.sqrt(h))))
    return round(line * DETOUR) or None


def route_link(start: str, end: str) -> str:
    """A link that opens the route in Google Maps, to read the real distance.

    A plain link costs nothing, and nothing is sent until someone clicks it.

    Args:
        start: From address.
        end: To address.

    Returns:
        The URL.
    """
    query = {"api": 1, "origin": start, "destination": end, "travelmode": "driving"}
    return f"https://www.google.com/maps/dir/?{urlencode(query)}"
