"""
Service area tool.

is_in_service_area(address: str) -> bool

Strategy (values come from config/business.json):
  1. Extract a 5-digit ZIP from the address (first match wins).
  2. If the ZIP is in `service_zips`, return True.
  3. Otherwise, check whether the address names one of `service_cities`.
"""

from __future__ import annotations

import re

from backend import config

_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


def is_in_service_area(address: str) -> bool:
    if not address:
        return False

    biz = config.business()
    zips = {str(z) for z in biz["service_zips"]}
    cities = [str(c).lower() for c in biz["service_cities"]]

    match = _ZIP_RE.search(address)
    if match and match.group(1) in zips:
        return True

    lowered = address.lower()
    return any(re.search(rf"\b{re.escape(city)}\b", lowered) for city in cities)
