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
