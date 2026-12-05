'use strict';
const test = require('node:test');
const assert = require('node:assert');
const OkoAlerts = require('../../app/static/js/alerts-core.js');

const LAYERS_ALL = { tornado: true, flood: true, thunderstorm: true };
const LAYERS_NONE = { tornado: false, flood: false, thunderstorm: false };

function alert(id, event, severity, extra = {}) {
    return { id, event, severity, headline: `${event} issued`, ...extra };
}
const home = (id, event, severity, extra = {}) =>
    alert(id, event, severity, { monitored_locations: ['Home'], ...extra });
const vp = (id, event, severity, extra = {}) =>
    alert(id, event, severity, { monitored_locations: ['Viewport SW'], ...extra });

function select(overrides = {}) {
    return OkoAlerts.selectAlerts({
        homeAlerts: [],
        viewportAlerts: [],
        viewportLoaded: false,
        testAlert: null,
        filters: { layers: LAYERS_ALL, severity: 'all' },
        inView: () => true,
        ...overrides,
    });
}

test('empty input yields an empty, consistent selection', () => {
    for (const r of [select(), OkoAlerts.selectAlerts()]) {
        assert.deepStrictEqual(r.list, []);
        assert.strictEqual(r.count, 0);
        assert.strictEqual(r.monitoredCount, 0);
        assert.strictEqual(r.inViewOnlyCount, 0);
        assert.strictEqual(r.banner, null);
        assert.deepStrictEqual(r.monitored, []);
    }
});

test('pan-away: home warning stays listed, counted and bannered', () => {
    const warning = home('h1', 'Tornado Warning', 'Extreme');
    const r = select({
        homeAlerts: [warning],
        viewportAlerts: [],
        viewportLoaded: true,
        inView: () => false, // map panned far from home
    });
    assert.strictEqual(r.count, 1);
    assert.strictEqual(r.list.length, r.count);
    assert.strictEqual(r.list[0].id, 'h1');
    assert.strictEqual(r.list[0].inViewOnly, false);
    assert.strictEqual(r.banner.id, 'h1');
    assert.strictEqual(r.monitoredCount, 1);
});

test('in-view-only alerts are flagged and sorted after monitored ones', () => {
    const r = select({
        homeAlerts: [home('h1', 'Wind Advisory', 'Minor')],
        viewportAlerts: [vp('v1', 'Tornado Warning', 'Extreme')],
        viewportLoaded: true,
    });
    assert.deepStrictEqual(r.list.map((a) => a.id), ['h1', 'v1']);
    assert.deepStrictEqual(r.list.map((a) => a.inViewOnly), [false, true]);
    assert.strictEqual(r.monitoredCount, 1);
    assert.strictEqual(r.inViewOnlyCount, 1);
    assert.strictEqual(r.count, 2);
    // A viewport-only alert never becomes the banner.
    assert.strictEqual(r.banner.id, 'h1');
});

test('in-view-only alerts outside the map view are dropped', () => {
    const r = select({
        viewportAlerts: [vp('v1', 'Heat Advisory', 'Minor'), vp('v2', 'Flood Warning', 'Severe')],
        viewportLoaded: true,
        inView: (a) => a.id === 'v2',
    });
    assert.deepStrictEqual(r.list.map((a) => a.id), ['v2']);
});

test('viewport alerts are ignored until the viewport has loaded', () => {
    const r = select({ viewportAlerts: [vp('v1', 'Flood Warning', 'Severe')], viewportLoaded: false });
    assert.strictEqual(r.count, 0);
});

test('de-duplicates by id across home and viewport and merges locations', () => {
    const r = select({
        homeAlerts: [home('same', 'Flood Warning', 'Severe')],
        viewportAlerts: [vp('same', 'Flood Warning', 'Severe'), vp('other', 'Heat Advisory', 'Minor')],
        viewportLoaded: true,
    });
    assert.deepStrictEqual(r.list.map((a) => a.id), ['same', 'other']);
    assert.strictEqual(r.list[0].inViewOnly, false);
    assert.deepStrictEqual(r.list[0].monitored_locations.sort(), ['Home', 'Viewport SW']);
    assert.strictEqual(r.count, r.list.length);
});

test('a viewport copy tagged only with a pseudo-location does not demote a home alert', () => {
    const r = select({
        homeAlerts: [home('x', 'Tornado Warning', 'Extreme')],
        viewportAlerts: [vp('x', 'Tornado Warning', 'Extreme')],
        viewportLoaded: true,
    });
    assert.strictEqual(r.inViewOnlyCount, 0);
});

test('layer filters cannot hide a monitored Severe/Extreme alert', () => {
    const r = select({
        homeAlerts: [
            home('t1', 'Tornado Warning', 'Extreme'),
            home('f1', 'Flood Warning', 'Severe'),
            home('s1', 'Severe Thunderstorm Watch', 'Moderate'),
        ],
        filters: { layers: LAYERS_NONE, severity: 'all' },
    });
    assert.deepStrictEqual(r.list.map((a) => a.id).sort(), ['f1', 't1']);
    assert.strictEqual(r.banner.id, 't1');
    // Ticker/chart set ignores layer toggles entirely.
    assert.strictEqual(r.monitored.length, 3);
    // The strict predicate (used for polygons) still hides them.
    assert.strictEqual(OkoAlerts.passesLayerFilters(r.list[0], LAYERS_NONE), false);
});

test('layer filters still hide in-view-only alerts, even severe ones', () => {
    const r = select({
        viewportAlerts: [vp('v1', 'Tornado Warning', 'Extreme')],
        viewportLoaded: true,
        filters: { layers: LAYERS_NONE, severity: 'all' },
    });
    assert.strictEqual(r.count, 0);
});

test('severity dropdown narrows the list but not the banner', () => {
    const r = select({
        homeAlerts: [home('a', 'Tornado Warning', 'Extreme'), home('b', 'Wind Advisory', 'Minor')],
        filters: { layers: LAYERS_ALL, severity: 'minor' },
    });
    assert.deepStrictEqual(r.list.map((a) => a.id), ['b']);
    assert.strictEqual(r.count, 1);
    assert.strictEqual(r.banner.id, 'a');
});

test('test alert: listed as monitored, banner only when nothing real is active', () => {
    const test = alert('synthetic-test-alert', 'Tornado Warning', 'Severe', { synthetic: true });

    let r = select({ testAlert: test });
    assert.strictEqual(r.banner.id, 'synthetic-test-alert');
    assert.strictEqual(r.count, 1);
    assert.strictEqual(r.list[0].inViewOnly, false);

    r = select({ testAlert: test, homeAlerts: [home('h1', 'Wind Advisory', 'Minor')] });
    assert.strictEqual(r.banner.id, 'h1', 'a real alert outranks the test alert for the banner');
    assert.strictEqual(r.count, 2);
    assert.ok(r.monitored.some((a) => a.synthetic), 'test alert still appears in the ticker set');
});

test('priority: Tornado Warning outranks Wind Advisory; ties break on severity', () => {
    assert.ok(OkoAlerts.bannerPriority(OkoAlerts.bannerTone({ event: 'Tornado Warning' }))
        > OkoAlerts.bannerPriority(OkoAlerts.bannerTone({ event: 'Wind Advisory' })));
    const r = select({
        homeAlerts: [
            home('adv', 'Wind Advisory', 'Minor'),
            home('watch', 'Flood Watch', 'Moderate'),
            home('warn', 'Tornado Warning', 'Extreme'),
        ],
    });
    assert.deepStrictEqual(r.list.map((a) => a.id), ['warn', 'watch', 'adv']);
    assert.strictEqual(r.banner.id, 'warn');

    const tie = select({
        homeAlerts: [home('m', 'Flood Warning', 'Moderate'), home('e', 'Flood Warning', 'Extreme')],
    });
    assert.deepStrictEqual(tie.list.map((a) => a.id), ['e', 'm']);
});

test('classification helpers', () => {
    assert.strictEqual(OkoAlerts.sevClass('Extreme'), 'extreme');
    assert.strictEqual(OkoAlerts.sevClass(undefined), 'unknown');
    assert.strictEqual(OkoAlerts.bannerTone({ severity: 'Severe', event: 'Odd Event' }), 'warning');
    assert.strictEqual(OkoAlerts.displaySubtype({ event: 'Severe Thunderstorm Warning' }), 'thunderstorm');
    assert.deepStrictEqual(OkoAlerts.monitoredLocationNames({ monitored_locations: ['Viewport Area', 'Home', 'Viewport Center'] }), ['Home']);
    assert.deepStrictEqual(OkoAlerts.monitoredLocationNames({ monitored_locations: ['Viewport SW'] }), []);
    assert.deepStrictEqual(OkoAlerts.monitoredLocationNames({}), []);
    assert.strictEqual(OkoAlerts.affectsMonitoredLocation({ monitored_locations: ['Viewport NE'] }), false);
    assert.strictEqual(OkoAlerts.affectsMonitoredLocation({ monitored_locations: ['Home'] }), true);
    assert.strictEqual(OkoAlerts.bannerLabel({ event: 'Tornado Warning', synthetic: true }, 'warning'),
        'TEST — TORNADO WARNING');
});

test('selectAlerts does not mutate its inputs', () => {
    const homeAlerts = [home('h1', 'Flood Warning', 'Severe')];
    const snapshot = JSON.stringify(homeAlerts);
    select({ homeAlerts, viewportAlerts: [vp('h1', 'Flood Warning', 'Severe')], viewportLoaded: true });
    assert.strictEqual(JSON.stringify(homeAlerts), snapshot);
});

test('warningHazard separates tornado, thunderstorm and flood warnings', () => {
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Tornado Warning' }), 'tornado');
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Severe Thunderstorm Warning' }), 'thunderstorm');
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Flash Flood Warning' }), 'flood');
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Snow Squall Warning' }), 'other');
});

test('warningHazard goes by the event, not by a tornado mention in the headline', () => {
    const svr = { event: 'Severe Thunderstorm Warning', headline: 'Severe Thunderstorm Warning, tornado possible' };
    assert.strictEqual(OkoAlerts.warningHazard(svr), 'thunderstorm');
});

test('warningHazard is null for anything that is not a warning', () => {
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Tornado Watch' }), null);
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Flood Advisory' }), null);
    assert.strictEqual(OkoAlerts.warningHazard({ event: 'Special Weather Statement' }), null);
    assert.strictEqual(OkoAlerts.warningHazard({}), null);
});
