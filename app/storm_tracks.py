"""Radar-tracked storm cells and where a straight line says they are heading.

The source is the NEXRAD storm-attribute table: for every cell a radar is
tracking it gives a position, a motion vector and a few hazard indicators. One
storm is usually seen by several radars at once, and most cells are ordinary
showers, so this module reduces the national table to the significant cells in
a map view, one entry per storm.

Everything here is pure. The feed is third-party input: every field is coerced
to a number or matched against a whitelist before it leaves this module, and
nothing from it is passed through as free text.

A cell track is an extrapolation of current radar motion. It is not an NWS
forecast and must never feed the threat tier or notifications.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

MAX_CELL_AGE_SEC = 15 * 60
MIN_SPEED_KT = 3.0
MAX_SPEED_KT = 120.0
MIN_REFLECTIVITY_DBZ = 45.0
DUPLICATE_RADIUS_KM = 12.0
MAX_CELLS_PER_VIEW = 60
KT_TO_MPH = 1.15078

_RADAR_ID = re.compile(r"^[A-Z0-9]{3,4}$")
_CELL_ID = re.compile(r"^[A-Z0-9]{1,3}$")
_KIND_RANK = {"storm": 0, "hail": 1, "rotation": 2}
_TVS_VALUES = {"TVS", "ETVS"}
# Mesocyclone strength rank at or above which a cell is drawn as rotating.
_MESO_RANK_ROTATION = 5


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _meso_rank(value: Any) -> int:
    """Leading digits of the mesocyclone field ('6', '3L', 'NONE', 'UNCO')."""
    match = re.match(r"^\d{1,2}", str(value or "").strip())
    return int(match.group(0)) if match else 0


def _parse_valid(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular distance; accurate enough at duplicate-detection range."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2.0))
    y = math.radians(lat2 - lat1)
    return math.hypot(x, y) * 6371.0


def normalize_cell(feature: Any, now: float) -> dict[str, Any] | None:
    """One feed feature as a clean cell, or None if it is unusable or insignificant."""
    if not isinstance(feature, dict):
        return None
    props = feature.get("properties")
    geometry = feature.get("geometry")
    if not isinstance(props, dict) or not isinstance(geometry, dict):
        return None
    coords = geometry.get("coordinates")
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None
    lon, lat = _number(coords[0]), _number(coords[1])
    if lat is None or lon is None or not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
        return None

    radar = str(props.get("nexrad") or "").strip().upper()
    cell_id = str(props.get("storm_id") or "").strip().upper()
    if not _RADAR_ID.match(radar) or not _CELL_ID.match(cell_id):
        return None

    valid = _parse_valid(props.get("valid"))
    if valid is None:
        return None
    age = now - valid.timestamp()
    if age > MAX_CELL_AGE_SEC or age < -300:
        return None

    speed_kt = _number(props.get("sknt"))
    from_deg = _number(props.get("drct"))
    if speed_kt is None or from_deg is None or not (MIN_SPEED_KT <= speed_kt <= MAX_SPEED_KT):
        return None

    max_dbz = _number(props.get("max_dbz")) or 0.0
    hail_prob = max(0.0, min(100.0, _number(props.get("posh")) or 0.0))
    hail_size = max(0.0, min(10.0, _number(props.get("max_size")) or 0.0))
    tvs = str(props.get("tvs") or "").strip().upper() in _TVS_VALUES
    meso = _meso_rank(props.get("meso"))

    if tvs or meso >= _MESO_RANK_ROTATION:
        kind = "rotation"
    elif hail_prob >= 50.0 or hail_size >= 1.0:
        kind = "hail"
    else:
        kind = "storm"
    if kind == "storm" and max_dbz < MIN_REFLECTIVITY_DBZ:
        return None

    return {
        "id": f"{radar}-{cell_id}",
        "radar": radar,
        "lat": round(lat, 4),
        "lon": round(lon, 4),
        # The feed reports where the cell is coming FROM, like a wind direction.
        "heading_deg": round((from_deg + 180.0) % 360.0, 1),
        "speed_kt": round(speed_kt, 1),
        "speed_mph": round(speed_kt * KT_TO_MPH, 1),
        "kind": kind,
        "max_dbz": round(max_dbz, 1),
        "hail_probability": round(hail_prob),
        "hail_size_in": round(hail_size, 2),
        "tornado_signature": tvs,
        "rotation_rank": meso,
        "valid": valid.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "_range": _number(props.get("range")) or 9999.0,
    }


def _merge_duplicates(cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one cell per storm: the view from the nearest radar, with the worst hazard seen."""
    kept: list[dict[str, Any]] = []
    for cell in sorted(cells, key=lambda c: (c["_range"], c["id"])):
        twin = next(
            (k for k in kept if _distance_km(k["lat"], k["lon"], cell["lat"], cell["lon"]) <= DUPLICATE_RADIUS_KM),
            None,
        )
        if twin is None:
            kept.append(cell)
            continue
        if _KIND_RANK[cell["kind"]] > _KIND_RANK[twin["kind"]]:
            twin["kind"] = cell["kind"]
        twin["tornado_signature"] = twin["tornado_signature"] or cell["tornado_signature"]
        twin["rotation_rank"] = max(twin["rotation_rank"], cell["rotation_rank"])
        twin["hail_probability"] = max(twin["hail_probability"], cell["hail_probability"])
        twin["hail_size_in"] = max(twin["hail_size_in"], cell["hail_size_in"])
    return kept


def cells_in_view(
    raw: Any,
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    now: float,
    limit: int = MAX_CELLS_PER_VIEW,
) -> list[dict[str, Any]]:
    """Significant storm cells inside the box, one per storm, most dangerous first."""
    features = raw.get("features") if isinstance(raw, dict) else None
    if not isinstance(features, list):
        return []
    in_box: list[dict[str, Any]] = []
    for feature in features:
        cell = normalize_cell(feature, now)
        if cell and min_lat <= cell["lat"] <= max_lat and min_lon <= cell["lon"] <= max_lon:
            in_box.append(cell)
    merged = _merge_duplicates(in_box)
    merged.sort(key=lambda c: (-_KIND_RANK[c["kind"]], -c["max_dbz"], c["id"]))
    return [{k: v for k, v in cell.items() if not k.startswith("_")} for cell in merged[: max(0, int(limit))]]


# --- Closest approach to a monitored location --------------------------------

KM_PER_MILE = 1.609344
APPROACH_MAX_MISS_KM = 40.0        # about 25 miles either side of the centre line
APPROACH_MAX_ETA_MIN = 180.0
APPROACH_SEARCH_DEG = 3.5          # how far around a location to look for cells
MAX_APPROACHING = 8
# Past this, a straight line says little about where a storm will be.
APPROACH_LOW_CONFIDENCE_MIN = 60.0


def closest_approach(cell: dict[str, Any], lat: float, lon: float, now: float) -> dict[str, Any] | None:
    """Where and when the cell's straight-line track passes nearest a point.

    None when the cell is moving away, has already passed, or the pass is too
    distant or too far off to mean anything. The time accounts for the age of
    the radar scan: the cell has kept moving since it was observed.
    """
    valid = _parse_valid(cell.get("valid"))
    speed_kt = _number(cell.get("speed_kt"))
    heading = _number(cell.get("heading_deg"))
    cell_lat, cell_lon = _number(cell.get("lat")), _number(cell.get("lon"))
    if valid is None or speed_kt is None or heading is None or cell_lat is None or cell_lon is None or speed_kt <= 0:
        return None

    # Flat-earth offsets in km with the point at the origin; fine at these ranges.
    x = math.radians(cell_lon - lon) * math.cos(math.radians((cell_lat + lat) / 2.0)) * 6371.0
    y = math.radians(cell_lat - lat) * 6371.0
    vx, vy = math.sin(math.radians(heading)), math.cos(math.radians(heading))
    along_km = -(x * vx + y * vy)
    if along_km < 0:
        return None
    miss_km = abs(x * vy - y * vx)
    km_per_min = speed_kt * 1.852 / 60.0
    eta_min = along_km / km_per_min - (now - valid.timestamp()) / 60.0
    if eta_min < -5.0 or eta_min > APPROACH_MAX_ETA_MIN or miss_km > APPROACH_MAX_MISS_KM:
        return None
    eta = max(0, round(eta_min))
    return {
        "miss_mi": round(miss_km / KM_PER_MILE, 1),
        "eta_min": eta,
        "at": datetime.fromtimestamp(now + eta * 60.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "distance_mi": round(math.hypot(x, y) / KM_PER_MILE),
        "confidence": "low" if eta > APPROACH_LOW_CONFIDENCE_MIN else "fair",
    }


def _clean_locations(locations: Any) -> list[tuple[float, float, str]]:
    cleaned: list[tuple[float, float, str]] = []
    for loc in locations if isinstance(locations, list) else []:
        if not isinstance(loc, dict):
            continue
        lat, lon = _number(loc.get("lat")), _number(loc.get("lon"))
        if lat is None or lon is None:
            continue
        cleaned.append((lat, lon, str(loc.get("label") or "Location")[:60]))
    return cleaned


def nearest_approach(cell: dict[str, Any], locations: Any, now: float) -> dict[str, Any] | None:
    """The closest pass this cell makes to any monitored location, labelled with which one."""
    best: dict[str, Any] | None = None
    for lat, lon, label in _clean_locations(locations):
        approach = closest_approach(cell, lat, lon, now)
        if approach and (best is None or approach["miss_mi"] < best["miss_mi"]):
            best = {"location": label, **approach}
    return best


def approaching_cells(raw: Any, locations: Any, now: float, limit: int = MAX_APPROACHING) -> list[dict[str, Any]]:
    """Cells whose track passes near a monitored location: worst hazard first, then soonest.

    Independent of any map view: a storm two hours out is usually off screen.
    """
    found: dict[str, dict[str, Any]] = {}
    for lat, lon, _label in _clean_locations(locations):
        nearby = cells_in_view(
            raw,
            lat - APPROACH_SEARCH_DEG, lon - APPROACH_SEARCH_DEG,
            lat + APPROACH_SEARCH_DEG, lon + APPROACH_SEARCH_DEG,
            now, limit=500,
        )
        for cell in nearby:
            approach = nearest_approach(cell, locations, now)
            if approach is None:
                continue
            known = found.get(cell["id"])
            if known is None or approach["miss_mi"] < known["approach"]["miss_mi"]:
                found[cell["id"]] = {**cell, "approach": approach}
    ordered = sorted(
        found.values(),
        key=lambda c: (-_KIND_RANK[c["kind"]], c["approach"]["eta_min"], c["approach"]["miss_mi"], c["id"]),
    )
    return ordered[: max(0, int(limit))]
