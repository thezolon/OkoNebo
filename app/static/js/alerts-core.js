/*
 * alerts-core.js -- pure alert classification and selection.
 *
 * No DOM, no Leaflet, no globals read, no clock. Everything the decision needs is
 * passed in, so the one rule "which alerts count" can be unit-tested in node
 * (tests/js/alerts-core.test.js) and the ticker, list, badge, polygons and chart
 * markers can all be derived from a single selectAlerts() result.
 */
(function (root) {
    'use strict';

    function sevClass(sev) {
        const s = (sev || '').toLowerCase();
        if (s.includes('extreme')) return 'extreme';
        if (s.includes('severe')) return 'severe';
        if (s.includes('moderate')) return 'moderate';
        if (s.includes('minor')) return 'minor';
        return 'unknown';
    }

    function bannerTone(alert) {
        const text = `${alert?.event || ''} ${alert?.headline || ''}`.toLowerCase();
        if (text.includes('warning')) return 'warning';
        if (text.includes('watch')) return 'watch';
        if (text.includes('advisory')) return 'advisory';
        if (text.includes('special weather statement') || text.includes('statement')) return 'statement';
        if (text.includes('outlook')) return 'outlook';

        const sev = sevClass(alert?.severity);
        if (sev === 'extreme' || sev === 'severe') return 'warning';
        if (sev === 'moderate') return 'watch';
        if (sev === 'minor') return 'advisory';
        return 'info';
    }

    function bannerLabel(alert, tone) {
        const event = String(alert?.event || '').trim();
        // The test alert carries a real event name ("Tornado Warning"). The card marks
        // it with a pill, but the ticker is the loudest thing on screen and must never
        // be mistakable for a live warning -- on a wall display nobody sees the card.
        if (alert?.synthetic) {
            return event && event.length <= 26 ? `TEST — ${event.toUpperCase()}` : 'TEST ALERT';
        }
        if (event && event.length <= 32) return event.toUpperCase();
        if (tone === 'warning') return 'ACTIVE WARNING';
        if (tone === 'watch') return 'ACTIVE WATCH';
        if (tone === 'advisory') return 'ACTIVE ADVISORY';
        if (tone === 'statement') return 'STATEMENT';
        if (tone === 'outlook') return 'OUTLOOK';
        return 'ACTIVE INFO';
    }

    function bannerPriority(tone) {
        if (tone === 'warning') return 6;
        if (tone === 'watch') return 5;
        if (tone === 'advisory') return 4;
        if (tone === 'statement') return 3;
        if (tone === 'outlook') return 2;
        return 1;
    }

    function severityRank(sev) {
        return { extreme: 4, severe: 3, moderate: 2, minor: 1 }[sevClass(sev)] || 0;
    }

    function displaySubtype(alert) {
        const text = `${alert?.event || ''} ${alert?.headline || ''}`.toLowerCase();
        if (text.includes('tornado')) return 'tornado';
        if (text.includes('flood')) return 'flood';
        if (text.includes('thunderstorm')) return 'thunderstorm';
        return 'other';
    }

    // The hazard a warning polygon is drawn for. Decided from the event name
    // alone: a Severe Thunderstorm Warning whose headline mentions a possible
    // tornado is still a thunderstorm warning and must not be drawn as a tornado.
    // Anything that is not a warning has no hazard colour and returns null.
    function warningHazard(alert) {
        if (bannerTone(alert) !== 'warning') return null;
        const event = String(alert?.event || '').toLowerCase();
        if (event.includes('tornado')) return 'tornado';
        if (event.includes('thunderstorm')) return 'thunderstorm';
        if (event.includes('flood')) return 'flood';
        return 'other';
    }

    // An alert counts as affecting you only when it is tied to a real monitored
    // location. Viewport sweeps come back tagged with pseudo-locations such as
    // "Viewport SW", which is how two Heat Advisories 300 miles away ended up
    // counted under a heading that reads "ACTIVE ALERTS" beside your own readings.
    function affectsMonitoredLocation(alert) {
        const locations = Array.isArray(alert?.monitored_locations) ? alert.monitored_locations : [];
        return locations.some((name) => !String(name).toLowerCase().startsWith('viewport'));
    }

    // The monitored locations an alert is tied to, without the "Viewport ..."
    // pseudo-locations. This is the only list that may be shown to a viewer:
    // "Monitoring: Viewport Area" told people a map-view alert was on their home.
    function monitoredLocationNames(alert) {
        const locations = Array.isArray(alert?.monitored_locations) ? alert.monitored_locations : [];
        return locations.filter((name) => !String(name).toLowerCase().startsWith('viewport'));
    }

    // Strict user layer toggles (what the map polygons obey). `layers` maps
    // 'tornado' | 'flood' | 'thunderstorm' to a boolean; other subtypes always pass.
    function passesLayerFilters(alert, layers) {
        const subtype = displaySubtype(alert);
        if (subtype === 'other') return true;
        return !!(layers && layers[subtype]);
    }

    // Layer toggles are a map-clutter control, never a way to lose a dangerous
    // alert for a place the user monitors.
    function passesListFilters(entry, layers) {
        if (passesLayerFilters(entry.alert, layers)) return true;
        const sev = sevClass(entry.alert.severity);
        return entry.monitored && (sev === 'severe' || sev === 'extreme');
    }

    function compareEntries(a, b) {
        const diff = (Number(b.monitored) - Number(a.monitored))
            || (bannerPriority(bannerTone(b.alert)) - bannerPriority(bannerTone(a.alert)))
            || (severityRank(b.alert.severity) - severityRank(a.alert.severity));
        return diff || (a.order - b.order);
    }

    /*
     * selectAlerts({ homeAlerts, viewportAlerts, viewportLoaded, testAlert, filters, inView })
     *   filters: { layers: {tornado, flood, thunderstorm}, severity: 'all' | 'extreme' | ... }
     *   inView(alert) -> boolean, supplied by the caller (map bounds in the app).
     * Returns:
     *   list            alerts to show; monitored first, then in-view-only, each
     *                   most dangerous first. Items are copies tagged `inViewOnly`.
     *   count           list.length (the badge)
     *   monitoredCount  list items that affect a monitored location
     *   inViewOnlyCount list items that are only in the map view
     *   banner          top real monitored alert; the test alert only when no real
     *                   alert is monitored-active; null when nothing at all
     *   monitored       every monitored alert (test alert included), layer and
     *                   severity filters ignored -- ticker text, chart markers
     * Alerts from homeAlerts are the monitored-location fetch and are always
     * monitored; viewport alerts are monitored only when tagged with a real
     * location. Ids are de-duplicated and monitored_locations merged.
     */
    function selectAlerts(args) {
        const {
            homeAlerts, viewportAlerts, viewportLoaded, testAlert, filters, inView,
        } = args || {};
        const layers = filters?.layers;
        const severity = filters?.severity || 'all';
        const inViewFn = typeof inView === 'function' ? inView : () => true;

        const byId = new Map();
        let order = 0;
        const add = (alert, forceMonitored) => {
            if (!alert) return;
            const key = alert.id != null ? String(alert.id) : null;
            const existing = key != null ? byId.get(key) : null;
            if (existing) {
                const merged = new Set([
                    ...(existing.alert.monitored_locations || []),
                    ...(Array.isArray(alert.monitored_locations) ? alert.monitored_locations : []),
                ]);
                existing.alert = { ...existing.alert, monitored_locations: [...merged] };
                existing.monitored = existing.monitored || forceMonitored || affectsMonitoredLocation(alert);
                return;
            }
            const entry = {
                alert,
                monitored: !!forceMonitored || affectsMonitoredLocation(alert),
                order: order++,
            };
            byId.set(key != null ? key : `#${entry.order}`, entry);
        };

        (Array.isArray(homeAlerts) ? homeAlerts : []).forEach((a) => add(a, true));
        if (testAlert) add(testAlert, true);
        if (viewportLoaded && Array.isArray(viewportAlerts)) viewportAlerts.forEach((a) => add(a, false));

        const entries = [...byId.values()].sort(compareEntries);
        const monitoredEntries = entries.filter((e) => e.monitored);

        const real = monitoredEntries.filter((e) => !e.alert.synthetic);
        const bannerEntry = (real.length ? real : monitoredEntries)[0] || null;

        const list = entries
            .filter((e) => passesListFilters(e, layers))
            .filter((e) => e.monitored || inViewFn(e.alert))
            .filter((e) => severity === 'all' || sevClass(e.alert.severity) === severity)
            .map((e) => ({ ...e.alert, inViewOnly: !e.monitored }));

        const inViewOnlyCount = list.filter((a) => a.inViewOnly).length;
        return {
            list,
            count: list.length,
            monitoredCount: list.length - inViewOnlyCount,
            inViewOnlyCount,
            banner: bannerEntry ? bannerEntry.alert : null,
            monitored: monitoredEntries.map((e) => e.alert),
        };
    }

    // ---- Threat tiers ------------------------------------------------------
    // Mirrors classify_alert() in app/threat.py so the browser and the server
    // agree on what a "warning" is.
    const TIERS = ['none', 'advisory', 'watch', 'warning', 'emergency'];

    function tierRank(tier) {
        const idx = TIERS.indexOf(String(tier || '').toLowerCase());
        return idx < 0 ? 0 : idx;
    }

    function tierOf(alert) {
        const event = String(alert?.event || '').trim().toLowerCase();
        const severity = String(alert?.severity || '').trim().toLowerCase();
        if (event.includes('emergency')) return 'emergency';
        if (event.includes(' warning')) return severity === 'extreme' ? 'emergency' : 'warning';
        if (event.includes(' watch')) return 'watch';
        if (event.includes('advisory') || event.includes('statement')) return 'advisory';
        if (severity === 'extreme') return 'emergency';
        if (severity === 'severe') return 'warning';
        if (severity === 'moderate') return 'watch';
        return 'advisory';
    }

    // The highest tier among REAL (non-test) alerts, or `fallback` when none.
    function highestRealTier(alerts, fallback) {
        let best = 'none';
        (Array.isArray(alerts) ? alerts : []).forEach((a) => {
            if (a && !a.synthetic && tierRank(tierOf(a)) > tierRank(best)) best = tierOf(a);
        });
        return best === 'none' && fallback ? fallback : best;
    }

    // ---- Automatic Storm Mode ----------------------------------------------
    // userOverride: null | 'on' | 'off'. Returns the new { on, auto, userOverride }.
    //   tier >= watch       on, automatically, unless the user turned it off
    //   tier <  watch       an 'off' override clears; auto mode ends; a manual
    //                       'on' stays on until the user unchecks it
    function stormModeDecision(args) {
        const { tier, userOverride } = args || {};
        const override = userOverride === 'on' || userOverride === 'off' ? userOverride : null;
        const elevated = tierRank(tier) >= tierRank('watch');
        if (override === 'on') return { on: true, auto: false, userOverride: 'on' };
        if (override === 'off') {
            // Respected for the rest of the event, forgotten once it is over.
            return { on: false, auto: false, userOverride: elevated ? 'off' : null };
        }
        // wasAuto needs no special case: auto mode is derived purely from the tier,
        // so it ends the moment the tier drops below "watch".
        return { on: elevated, auto: elevated, userOverride: null };
    }

    // What the checkbox means when the user flips it.
    function stormModeUserToggle(args) {
        const { checked, tier } = args || {};
        if (checked) return 'on';
        return tierRank(tier) >= tierRank('watch') ? 'off' : null;
    }

    // ---- Warning takeover --------------------------------------------------
    // First sentence of an instruction, or ~max characters, whichever is shorter.
    function instructionSnippet(text, max) {
        const limit = max || 200;
        const flat = String(text || '').replace(/\s+/g, ' ').trim();
        if (!flat) return '';
        const m = flat.match(/^(.+?[.!?])(\s|$)/);
        const first = m ? m[1] : flat;
        return first.length > limit ? `${first.slice(0, limit - 1).trimEnd()}…` : first;
    }

    // Decides whether the full-width takeover shows and what it carries.
    //   monitored: selection.monitored (test alert included)
    // Real warning/emergency alerts win; a test alert gets the takeover only when
    // it is the only thing active, and is flagged test:true so it is labelled.
    function takeoverModel(monitored) {
        const list = (Array.isArray(monitored) ? monitored : []).filter(Boolean);
        const real = list.filter((a) => !a.synthetic);
        const hot = real
            .map((alert, i) => ({ alert, i }))
            .filter((e) => tierRank(tierOf(e.alert)) >= tierRank('warning'))
            .sort((a, b) => (tierRank(tierOf(b.alert)) - tierRank(tierOf(a.alert)))
                || (severityRank(b.alert.severity) - severityRank(a.alert.severity))
                || (a.i - b.i))
            .map((e) => e.alert);
        if (hot.length) {
            return { test: false, tier: tierOf(hot[0]), primary: hot[0], more: hot.slice(1) };
        }
        if (real.length === 0) {
            const t = list.find((a) => a.synthetic);
            if (t && tierRank(tierOf(t)) >= tierRank('warning')) {
                return { test: true, tier: tierOf(t), primary: t, more: [] };
            }
        }
        return null;
    }

    // Stable string for "did anything the takeover shows change?" so a 30 s
    // refresh with the same warnings does not touch (and re-announce) the DOM.
    function takeoverSignature(model, extra) {
        if (!model) return '';
        const brief = (a) => [a.id, a.event, a.expires, a.areas_affected, a.instruction]
            .map((v) => String(v ?? '')).join('␟');
        return [model.test ? 'T' : 'R', model.tier, brief(model.primary),
            model.more.map(brief).join('␞'), extra || ''].join('␝');
    }

    // ---- Tab title ---------------------------------------------------------
    const APP_NAME = 'OkoNebo';

    function titleFor(args) {
        const { banner, tier, count, stale, baseTitle } = args || {};
        const base = baseTitle || APP_NAME;
        const prefix = stale ? '⏸ ' : '';
        const event = String(banner?.event || '').trim().toUpperCase();
        const short = event.length > 40 ? `${event.slice(0, 39).trimEnd()}…` : event;
        if (banner && banner.synthetic) return `${prefix}TEST — ${short || 'ALERT'} — ${APP_NAME}`;
        if (banner && tierRank(tier) >= tierRank('warning')) {
            return `${prefix}⚠ ${short || 'WARNING'} — ${APP_NAME}`;
        }
        if (Number(count) > 0) return `${prefix}(${count}) ${APP_NAME}`;
        return `${prefix}${base}`;
    }

    // ---- Alert freshness ---------------------------------------------------
    const FRESHNESS_STALE_AFTER_S = 120;
    const FRESHNESS_AGING_AFTER_S = 65;
    const FRESHNESS_STALE_FAILURES = 2;

    // asOf: unix SECONDS of the last real upstream fetch (server-reported) or null.
    // lastOkAt, now: epoch MILLISECONDS. restoredUnverified: alerts came from
    // localStorage and no fetch has succeeded yet.
    function alertFreshness(args) {
        const {
            asOf, serverStale, lastOkAt, consecutiveFailures, now, restoredUnverified,
        } = args || {};
        const nowMs = Number.isFinite(now) ? now : 0;
        const fails = Number(consecutiveFailures) || 0;
        const haveOk = Number.isFinite(lastOkAt);
        const haveAsOf = Number.isFinite(asOf);
        const refMs = haveAsOf ? asOf * 1000 : (haveOk ? lastOkAt : null);
        const ageSeconds = refMs == null ? null : Math.max(0, Math.round((nowMs - refMs) / 1000));
        const fetchAge = haveOk ? Math.max(0, Math.round((nowMs - lastOkAt) / 1000)) : null;

        let state;
        if (!haveOk) {
            state = restoredUnverified || fails >= FRESHNESS_STALE_FAILURES ? 'stale' : 'unknown';
        } else if (serverStale || fetchAge > FRESHNESS_STALE_AFTER_S || fails >= FRESHNESS_STALE_FAILURES) {
            state = 'stale';
        } else if (fails > 0 || fetchAge > FRESHNESS_AGING_AFTER_S) {
            state = 'aging';
        } else {
            state = 'fresh';
        }
        const label = {
            fresh: 'Alerts current',
            aging: 'Alerts may be delayed',
            stale: 'Alert data is stale',
            unknown: 'Alert status unknown',
        }[state];
        return { state, ageSeconds, label };
    }

    // base +/- ratio, never below floorMs. `rand` is injectable for tests.
    function jitteredDelay(baseMs, ratio, rand, floorMs) {
        const span = Math.max(1, Math.round(baseMs * ratio));
        const r = typeof rand === 'function' ? rand() : Math.random();
        return Math.max(floorMs || 0, baseMs + Math.floor(r * (span * 2 + 1)) - span);
    }

    // A usable IANA zone name, or undefined so callers fall back to the browser's.
    function safeTimeZone(tz) {
        if (!tz || typeof tz !== 'string') return undefined;
        try {
            new Intl.DateTimeFormat('en-US', { timeZone: tz });
            return tz;
        } catch (err) {
            return undefined;
        }
    }

    const OkoAlerts = {
        sevClass,
        bannerTone,
        bannerLabel,
        bannerPriority,
        severityRank,
        displaySubtype,
        warningHazard,
        affectsMonitoredLocation,
        monitoredLocationNames,
        passesLayerFilters,
        selectAlerts,
        TIERS,
        tierRank,
        tierOf,
        highestRealTier,
        stormModeDecision,
        stormModeUserToggle,
        instructionSnippet,
        takeoverModel,
        takeoverSignature,
        titleFor,
        alertFreshness,
        jitteredDelay,
        safeTimeZone,
    };

    root.OkoAlerts = OkoAlerts;
    if (typeof module !== 'undefined' && module.exports) module.exports = OkoAlerts;
})(globalThis);
