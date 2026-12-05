"""Tests for app/threat.py: one threat ladder, and the notification state machine."""
import unittest

from app import threat
from app.threat import ThreatMonitor, assess, classify_alert, tier_rank


def _alert(aid="a1", event="Wind Advisory", severity="Minor", **extra):
    return {"id": aid, "event": event, "severity": severity, **extra}


class ClassifyTests(unittest.TestCase):
    def test_table(self):
        cases = [
            (_alert(event="Tornado Warning", severity="Extreme"), "emergency"),
            (_alert(event="Tornado Emergency", severity="Extreme"), "emergency"),
            (_alert(event="Severe Thunderstorm Warning", severity="Severe"), "warning"),
            (_alert(event="Tornado Watch", severity="Severe"), "watch"),
            (_alert(event="Wind Advisory", severity="Minor"), "advisory"),
            (_alert(event="Special Weather Statement", severity="Moderate"), "advisory"),
            (_alert(event="Strange Event", severity="Severe"), "warning"),
            (_alert(event="Strange Event", severity="Extreme"), "emergency"),
            (_alert(event="Strange Event", severity="Moderate"), "watch"),
            (_alert(event="Strange Event", severity="Minor"), "advisory"),
            (_alert(event="Strange Event", severity=None), "advisory"),
            ({}, "advisory"),
        ]
        for alert, expected in cases:
            self.assertEqual(classify_alert(alert), expected, alert)

    def test_ladder_order(self):
        self.assertEqual(threat.TIERS, ("none", "advisory", "watch", "warning", "emergency"))
        self.assertLess(tier_rank("watch"), tier_rank("warning"))
        self.assertEqual(tier_rank("bogus"), 0)


class AssessTests(unittest.TestCase):
    def test_empty(self):
        a = assess([])
        self.assertEqual((a.tier, a.level, a.count, a.max_severity, a.top_alert), ("none", "default", 0, "none", None))

    def test_legacy_mapping(self):
        self.assertEqual(
            threat.LEGACY_LEVEL,
            {"none": "default", "advisory": "approaching", "watch": "approaching",
             "warning": "active", "emergency": "active"},
        )

    def test_top_alert_and_tiebreak(self):
        alerts = [
            _alert("w1", "Flash Flood Warning", "Moderate", effective="2026-01-01T00:00:00Z"),
            _alert("w2", "Severe Thunderstorm Warning", "Severe", effective="2026-01-01T01:00:00Z"),
            _alert("w3", "Severe Thunderstorm Warning", "Severe", effective="2026-01-01T02:00:00Z"),
        ]
        a = assess(alerts)
        self.assertEqual(a.tier, "warning")
        self.assertEqual(a.level, "active")
        self.assertEqual(a.top_alert["id"], "w3")  # severity tie, most recent wins
        self.assertEqual(a.max_severity, "severe")
        self.assertEqual(a.count, 3)
        self.assertEqual(a.alert_tiers["w1"], "warning")

    def test_viewport_only_ignored(self):
        alerts = [
            _alert("v1", "Tornado Warning", "Extreme", monitored_locations=["Viewport SW"]),
            _alert("h1", "Wind Advisory", "Minor", monitored_locations=["Home"]),
        ]
        a = assess(alerts)
        self.assertEqual(a.tier, "advisory")
        self.assertEqual(a.count, 1)
        self.assertNotIn("v1", a.alert_tiers)

    def test_affects_monitored_location(self):
        self.assertTrue(threat.affects_monitored_location({}))
        self.assertTrue(threat.affects_monitored_location({"monitored_locations": []}))
        self.assertTrue(threat.affects_monitored_location({"monitored_locations": ["Viewport N", "Home"]}))
        self.assertFalse(threat.affects_monitored_location({"monitored_locations": ["Viewport N"]}))

    def test_malformed_does_not_raise(self):
        a = assess([{"event": None}, {"id": "x"}, {}])
        self.assertEqual(a.count, 3)


class _Store:
    def __init__(self, state=None):
        self.state = state

    def load(self):
        return self.state

    def save(self, value):
        self.state = value


def _monitor(store=None):
    store = store or _Store()
    return ThreatMonitor(store.load, store.save), store


def _kinds(events):
    return [(e.kind, e.tier) for e in events]


class MonitorTests(unittest.TestCase):
    def test_first_run_with_warning_emits(self):
        m, _ = _monitor()
        events = m.observe([_alert("t1", "Tornado Warning", "Extreme")], 1.0)
        self.assertEqual([e.kind for e in events], ["transition"])
        self.assertEqual(events[0].current.level, "active")
        self.assertEqual(events[0].previous["level"], "default")

    def test_no_state_no_alerts_emits_nothing(self):
        m, _ = _monitor()
        self.assertEqual(m.observe([], 1.0), [])

    def test_idempotent(self):
        m, _ = _monitor()
        alerts = [_alert("t1", "Tornado Warning", "Extreme")]
        self.assertTrue(m.observe(alerts, 1.0))
        self.assertEqual(m.observe(alerts, 2.0), [])

    def test_restart_with_saved_state(self):
        m, store = _monitor()
        alerts = [_alert("t1", "Tornado Warning", "Extreme")]
        m.observe(alerts, 1.0)
        m2, _ = _monitor(store)
        self.assertEqual(m2.observe(alerts, 5.0), [])

    def test_regression_advisory_then_warning(self):
        m, _ = _monitor()
        adv = _alert("w1", "Wind Advisory", "Minor")
        first = m.observe([adv], 1.0)
        self.assertEqual([e.kind for e in first], ["transition"])  # default -> approaching
        warn = _alert("t1", "Tornado Warning", "Extreme")
        events = m.observe([adv, warn], 2.0)
        # approaching -> active is a legacy transition; the warning is its top alert.
        self.assertEqual([e.kind for e in events], ["transition"])
        self.assertEqual(events[0].current.top_alert["id"], "t1")

    def test_second_warning_while_already_active_emits_alert(self):
        m, _ = _monitor()
        w1 = _alert("w1", "Severe Thunderstorm Warning", "Severe")
        m.observe([w1], 1.0)
        w2 = _alert("w2", "Flash Flood Warning", "Moderate")
        events = m.observe([w1, w2], 2.0)
        self.assertEqual(_kinds(events), [("alert", "warning")])
        self.assertEqual(events[0].alert["id"], "w2")

    def test_no_duplicate_alert_for_transition_top_alert(self):
        m, _ = _monitor()
        events = m.observe(
            [_alert("t1", "Tornado Warning", "Extreme"), _alert("w1", "Flash Flood Warning", "Moderate")],
            1.0,
        )
        kinds = [(e.kind, e.alert["id"] if e.kind == "alert" else None) for e in events]
        self.assertEqual(kinds, [("transition", None), ("alert", "w1")])

    def test_escalation_notifies_again(self):
        m, _ = _monitor()
        m.observe([_alert("t1", "Tornado Warning", "Severe")], 1.0)
        events = m.observe([_alert("t1", "Tornado Warning", "Extreme")], 2.0)
        self.assertEqual(_kinds(events), [("alert", "emergency")])

    def test_deescalation_transition(self):
        m, _ = _monitor()
        m.observe([_alert("t1", "Tornado Warning", "Extreme")], 1.0)
        events = m.observe([], 2.0)
        self.assertEqual([e.kind for e in events], ["transition"])
        self.assertEqual(events[0].current.level, "default")
        self.assertEqual(events[0].previous["level"], "active")

    def test_advisory_never_emits_alert_event(self):
        m, _ = _monitor()
        m.observe([_alert("w1", "Wind Advisory", "Minor")], 1.0)
        events = m.observe([_alert("w1", "Wind Advisory", "Minor"), _alert("w2", "Dense Fog Advisory")], 2.0)
        self.assertEqual(events, [])

    def test_viewport_only_warning_ignored(self):
        m, _ = _monitor()
        events = m.observe([_alert("v", "Tornado Warning", "Extreme", monitored_locations=["Viewport SW"])], 1.0)
        self.assertEqual(events, [])

    def test_pruning(self):
        m, store = _monitor()
        m.observe([_alert("a", "Flash Flood Warning", "Severe"), _alert("b", "Tornado Warning", "Severe")], 1.0)
        self.assertEqual(set(store.state["notified"]), {"a", "b"})
        m.observe([_alert("b", "Tornado Warning", "Severe")], 2.0)
        self.assertEqual(set(store.state["notified"]), {"b"})
        # an expired-then-reissued id notifies again
        events = m.observe([_alert("b", "Tornado Warning", "Severe"), _alert("a", "Flash Flood Warning", "Severe")], 3.0)
        self.assertEqual([e.alert["id"] for e in events], ["a"])

    def test_state_shape_persisted(self):
        m, store = _monitor()
        m.observe([_alert("t1", "Tornado Warning", "Extreme")], 1.0)
        self.assertEqual(store.state, {"tier": "emergency", "notified": {"t1": "emergency"}})

    def test_malformed_alerts_do_not_raise(self):
        m, _ = _monitor()
        events = m.observe(
            [{}, {"event": None, "severity": None}, "junk", _alert("t1", "Tornado Warning", "Extreme")], 1.0
        )
        self.assertEqual([e.kind for e in events], ["transition"])

    def test_load_failure_degrades(self):
        def boom():
            raise RuntimeError("store down")

        saved = []
        m = ThreatMonitor(boom, saved.append)
        events = m.observe([_alert("t1", "Tornado Warning", "Extreme")], 1.0)
        self.assertEqual([e.kind for e in events], ["transition"])


if __name__ == "__main__":
    unittest.main()
