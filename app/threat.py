"""One definition of "how dangerous is the weather right now".

Pure module: no I/O, no globals. Alerts go in, a tier comes out. ``ThreatMonitor``
turns successive observations into the notifications the owner should receive and
keeps its small state behind a load/save seam so it survives a restart.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

LOGGER = logging.getLogger("okonebo")

TIERS: tuple[str, ...] = ("none", "advisory", "watch", "warning", "emergency")

# The three-state vocabulary that webhooks and Home Assistant consumers already use.
LEGACY_LEVEL: dict[str, str] = {
    "none": "default",
    "advisory": "approaching",
    "watch": "approaching",
    "warning": "active",
    "emergency": "active",
}

_SEVERITY_RANK: dict[str, int] = {"extreme": 4, "severe": 3, "moderate": 2, "minor": 1, "unknown": 0}
_NOTIFY_FROM_RANK = 3  # warning and above are announced individually


def tier_rank(tier: str) -> int:
    """Position on the ladder; unknown names rank as "none"."""
    try:
        return TIERS.index(tier)
    except ValueError:
        return 0


def _severity_rank(value: Any) -> int:
    return _SEVERITY_RANK.get(str(value or "").strip().lower(), 0)


def classify_alert(alert: dict[str, Any]) -> str:
    """Map one NWS alert to a tier, from its event text and then its severity."""
    event = str(alert.get("event") or "").strip().lower() if isinstance(alert, dict) else ""
    severity = str(alert.get("severity") or "").strip().lower() if isinstance(alert, dict) else ""
    if "emergency" in event:
        return "emergency"
    if event.endswith(" warning") or " warning" in event:
        return "emergency" if severity == "extreme" else "warning"
    if " watch" in event or event.endswith(" watch"):
        return "watch"
    if "advisory" in event or "statement" in event:
        return "advisory"
    if severity == "extreme":
        return "emergency"
    if severity == "severe":
        return "warning"
    if severity == "moderate":
        return "watch"
    return "advisory"


def affects_monitored_location(alert: dict[str, Any]) -> bool:
    """Viewport sweeps tag alerts with pseudo-locations such as 'Viewport SW'."""
    locations = alert.get("monitored_locations")
    if not isinstance(locations, list):
        # Point queries carry no location tags; those are already local.
        return True
    if not locations:
        return True
    return any(not str(name).lower().startswith("viewport") for name in locations)


@dataclass(frozen=True)
class ThreatAssessment:
    tier: str
    level: str
    top_alert: dict[str, Any] | None
    max_severity: str
    count: int
    alert_tiers: dict[str, str] = field(default_factory=dict)


def assess(alerts: list[dict[str, Any]]) -> ThreatAssessment:
    """Summarise the alerts that affect a monitored location."""
    local = [a for a in (alerts or []) if isinstance(a, dict) and affects_monitored_location(a)]
    if not local:
        return ThreatAssessment("none", LEGACY_LEVEL["none"], None, "none", 0, {})

    def _key(alert: dict[str, Any]) -> tuple[int, int, str]:
        when = str(alert.get("effective") or alert.get("sent") or "")
        return (tier_rank(classify_alert(alert)), _severity_rank(alert.get("severity")), when)

    top = max(local, key=_key)
    tier = classify_alert(top)

    max_rank = 0
    max_severity = "unknown"
    for alert in local:
        rank = _severity_rank(alert.get("severity"))
        if rank > max_rank:
            max_rank = rank
            max_severity = str(alert.get("severity")).strip().lower()

    alert_tiers = {
        str(a["id"]): classify_alert(a) for a in local if a.get("id") not in (None, "")
    }
    return ThreatAssessment(tier, LEGACY_LEVEL[tier], top, max_severity, len(local), alert_tiers)


@dataclass(frozen=True)
class ThreatEvent:
    """Something the owner should be told about.

    kind "transition": the legacy level changed (``previous`` is a summary dict).
    kind "alert": one warning-tier alert is new, or escalated (``alert``, ``tier``).
    """

    kind: str
    current: ThreatAssessment
    previous: dict[str, str] | None = None
    alert: dict[str, Any] | None = None
    tier: str | None = None
    alerts: list[dict[str, Any]] = field(default_factory=list)


class ThreatMonitor:
    """Decides what to announce. State: {"tier": str, "notified": {alert_id: tier}}."""

    def __init__(
        self,
        load: Callable[[], dict[str, Any] | None],
        save: Callable[[dict[str, Any]], None],
    ) -> None:
        self._load = load
        self._save = save
        self._state: dict[str, Any] | None = None

    def _ensure_loaded(self) -> dict[str, Any]:
        if self._state is None:
            raw: Any = None
            try:
                raw = self._load()
            except Exception as exc:  # a broken store must not silence warnings
                LOGGER.warning("threat state load failed (%s); starting fresh", type(exc).__name__)
            state: dict[str, Any] = {"tier": "none", "notified": {}}
            if isinstance(raw, dict):
                tier = raw.get("tier")
                if isinstance(tier, str) and tier in TIERS:
                    state["tier"] = tier
                notified = raw.get("notified")
                if isinstance(notified, dict):
                    state["notified"] = {str(k): str(v) for k, v in notified.items()}
            self._state = state
        return self._state

    def observe(self, alerts: list[dict[str, Any]], now: float) -> list[ThreatEvent]:
        state = self._ensure_loaded()
        clean = [a for a in (alerts or []) if isinstance(a, dict)]
        current = assess(clean)
        events: list[ThreatEvent] = []

        previous_tier = state["tier"]
        previous_level = LEGACY_LEVEL.get(previous_tier, "default")
        top_id = (
            str(current.top_alert["id"])
            if current.top_alert is not None and current.top_alert.get("id") not in (None, "")
            else None
        )
        transitioned = current.level != previous_level
        if transitioned:
            events.append(
                ThreatEvent(
                    kind="transition",
                    current=current,
                    previous={"tier": previous_tier, "level": previous_level},
                    tier=current.tier,
                    alerts=[a for a in clean if affects_monitored_location(a)],
                )
            )

        notified: dict[str, str] = dict(state["notified"])
        present = {str(a["id"]) for a in clean if a.get("id") not in (None, "")}
        new_notified = {k: v for k, v in notified.items() if k in present}

        for alert in clean:
            if alert.get("id") in (None, "") or not affects_monitored_location(alert):
                continue
            alert_id = str(alert["id"])
            tier = current.alert_tiers.get(alert_id) or classify_alert(alert)
            if tier_rank(tier) < _NOTIFY_FROM_RANK:
                continue
            if tier_rank(new_notified.get(alert_id, "none")) >= tier_rank(tier):
                continue
            new_notified[alert_id] = tier
            if transitioned and alert_id == top_id:
                continue  # already announced as the cause of the transition
            events.append(ThreatEvent(kind="alert", current=current, alert=alert, tier=tier))

        new_state = {"tier": current.tier, "notified": new_notified}
        if new_state != state:
            self._state = new_state
            try:
                self._save(new_state)
            except Exception as exc:
                LOGGER.warning("threat state save failed (%s)", type(exc).__name__)
        return events
