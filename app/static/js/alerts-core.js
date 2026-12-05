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

    // An alert counts as affecting you only when it is tied to a real monitored
    // location. Viewport sweeps come back tagged with pseudo-locations such as
    // "Viewport SW", which is how two Heat Advisories 300 miles away ended up
    // counted under a heading that reads "ACTIVE ALERTS" beside your own readings.
    function affectsMonitoredLocation(alert) {
        const locations = Array.isArray(alert?.monitored_locations) ? alert.monitored_locations : [];
        return locations.some((name) => !String(name).toLowerCase().startsWith('viewport'));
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

    const OkoAlerts = {
        sevClass,
        bannerTone,
        bannerLabel,
        bannerPriority,
        severityRank,
        displaySubtype,
        affectsMonitoredLocation,
        passesLayerFilters,
        selectAlerts,
    };

    root.OkoAlerts = OkoAlerts;
    if (typeof module !== 'undefined' && module.exports) module.exports = OkoAlerts;
})(globalThis);
