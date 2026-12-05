"""Пункты выдачи в видимой области карты по данным Photon / OpenStreetMap."""

import json
import re
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROVIDERS = {"ozon": "Ozon", "wb": "Wildberries", "yandex": "Яндекс Маркет"}
BRANDS = {
    "ozon": re.compile(r"\b(?:ozon|озон)\b", re.I),
    "wb": re.compile(r"\b(?:wildberries|вайлдберр?и[зс]|wb)\b", re.I),
    "yandex": re.compile(r"(?:яндекс|yandex)[\s.\-]*(?:маркет|market)", re.I),
}


@lru_cache(maxsize=256)
def find_points(provider, bounds, cache_period):
    west, south, east, north = bounds
    params = urlencode({
        "q": PROVIDERS[provider], "bbox": ",".join(map(str, bounds)),
        "lat": (north + south) / 2, "lon": (west + east) / 2, "limit": 50,
        "osm_tag": "shop:outpost",
    })
    request = Request("https://photon.komoot.io/api/?" + params,
                      headers={"User-Agent": "MysterySanta/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=6) as response:
        features = json.load(response)["features"]

    points = []
    for feature in features:
        tags = feature["properties"]
        if tags.get("osm_value") != "outpost" or not BRANDS[provider].search(tags.get("name", "")):
            continue
        lon, lat = feature["geometry"]["coordinates"]
        if not (west <= lon <= east and south <= lat <= north):
            continue
        address = ", ".join(filter(None, (tags.get("city") or tags.get("locality"),
                                           tags.get("street"), tags.get("housenumber"))))
        points.append({"lat": lat, "lon": lon, "address": address,
                       "complete": bool(tags.get("street") and tags.get("housenumber"))})
    return points
