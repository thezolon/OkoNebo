'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const A = require('../../app/static/js/alerts-core.js');

// ---- tierOf (mirror of app/threat.py classify_alert) ------------------------
test('tierOf follows the server ladder', () => {
    const table = [
        [{ event: 'Tornado Emergency', severity: 'Extreme' }, 'emergency'],
        [{ event: 'Flash Flood Emergency', severity: 'Severe' }, 'emergency'],
        [{ event: 'Tornado Warning', severity: 'Severe' }, 'warning'],
        [{ event: 'Tornado Warning', severity: 'Extreme' }, 'emergency'],
        [{ event: 'Severe Thunderstorm Warning', severity: 'Moderate' }, 'warning'],
        [{ event: 'Tornado Watch', severity: 'Severe' }, 'watch'],
        [{ event: 'Heat Advisory', severity: 'Moderate' }, 'advisory'],
        [{ event: 'Special Weather Statement', severity: 'Severe' }, 'advisory'],
        [{ event: 'Mystery', severity: 'Extreme' }, 'emergency'],
        [{ event: 'Mystery', severity: 'Severe' }, 'warning'],
        [{ event: 'Mystery', severity: 'Moderate' }, 'watch'],
        [{ event: 'Mystery', severity: 'Minor' }, 'advisory'],
        [{}, 'advisory'],
        [null, 'advisory'],
    ];
    table.forEach(([alert, tier]) => assert.strictEqual(A.tierOf(alert), tier, JSON.stringify(alert)));
});

// ---- stormModeDecision -------------------------------------------------------
test('storm mode turns on at watch and off when the tier falls', () => {
    let s = A.stormModeDecision({ tier: 'advisory', userOverride: null, wasAuto: false });
    assert.deepStrictEqual(s, { on: false, auto: false, userOverride: null });
    s = A.stormModeDecision({ tier: 'watch', userOverride: null, wasAuto: false });
    assert.deepStrictEqual(s, { on: true, auto: true, userOverride: null });
    s = A.stormModeDecision({ tier: 'emergency', userOverride: null, wasAuto: true });
    assert.strictEqual(s.on, true);
    s = A.stormModeDecision({ tier: 'advisory', userOverride: null, wasAuto: true });
    assert.deepStrictEqual(s, { on: false, auto: false, userOverride: null });
});

test('user turning it off during an event is respected until the tier drops, then clears', () => {
    const off = A.stormModeUserToggle({ checked: false, tier: 'warning' });
    assert.strictEqual(off, 'off');
    let s = A.stormModeDecision({ tier: 'warning', userOverride: off, wasAuto: true });
    assert.deepStrictEqual(s, { on: false, auto: false, userOverride: 'off' });
    s = A.stormModeDecision({ tier: 'emergency', userOverride: s.userOverride, wasAuto: false });
    assert.strictEqual(s.on, false);
    s = A.stormModeDecision({ tier: 'none', userOverride: s.userOverride, wasAuto: false });
    assert.deepStrictEqual(s, { on: false, auto: false, userOverride: null });
    // The next event switches it on again.
    s = A.stormModeDecision({ tier: 'watch', userOverride: s.userOverride, wasAuto: false });
    assert.strictEqual(s.on, true);
    assert.strictEqual(s.auto, true);
});

test('manual on stays on through a quiet tier until unchecked', () => {
    const on = A.stormModeUserToggle({ checked: true, tier: 'none' });
    assert.strictEqual(on, 'on');
    let s = A.stormModeDecision({ tier: 'none', userOverride: on, wasAuto: false });
    assert.deepStrictEqual(s, { on: true, auto: false, userOverride: 'on' });
    s = A.stormModeDecision({ tier: 'warning', userOverride: s.userOverride, wasAuto: false });
    assert.strictEqual(s.auto, false);
    // Unchecking while quiet leaves no override behind.
    assert.strictEqual(A.stormModeUserToggle({ checked: false, tier: 'none' }), null);
});

// ---- titleFor ----------------------------------------------------------------
test('titleFor covers warning, lower tiers, stale, test and base', () => {
    const warn = { event: 'Tornado Warning', severity: 'Severe' };
    assert.strictEqual(A.titleFor({ banner: warn, tier: 'warning', count: 2 }), '⚠ TORNADO WARNING — OkoNebo');
    assert.strictEqual(A.titleFor({ banner: warn, tier: 'emergency', count: 1, stale: true }), '⏸ ⚠ TORNADO WARNING — OkoNebo');
    assert.strictEqual(A.titleFor({ banner: { event: 'Heat Advisory' }, tier: 'advisory', count: 3 }), '(3) OkoNebo');
    assert.strictEqual(A.titleFor({ banner: null, tier: 'none', count: 0, baseTitle: 'Base' }), 'Base');
    assert.strictEqual(A.titleFor({ banner: null, tier: 'none', count: 0, stale: true, baseTitle: 'Base' }), '⏸ Base');
    const long = A.titleFor({ banner: { event: 'A'.repeat(80) }, tier: 'warning', count: 1 });
    assert.ok(long.length < 60, long);
    const test = A.titleFor({ banner: { event: 'Tornado Warning', synthetic: true }, tier: 'warning', count: 1 });
    assert.ok(test.startsWith('TEST'), test);
});

// ---- alertFreshness ----------------------------------------------------------
test('alertFreshness thresholds', () => {
    const now = 1_000_000_000;
    const base = { asOf: now / 1000 - 5, serverStale: false, lastOkAt: now - 10_000, consecutiveFailures: 0, now };
    assert.strictEqual(A.alertFreshness(base).state, 'fresh');
    assert.strictEqual(A.alertFreshness(base).ageSeconds, 5);
    assert.strictEqual(A.alertFreshness({ ...base, serverStale: true }).state, 'stale');
    assert.strictEqual(A.alertFreshness({ ...base, lastOkAt: now - 121_000 }).state, 'stale');
    assert.strictEqual(A.alertFreshness({ ...base, lastOkAt: now - 120_000 }).state, 'aging');
    assert.strictEqual(A.alertFreshness({ ...base, consecutiveFailures: 1 }).state, 'aging');
    assert.strictEqual(A.alertFreshness({ ...base, consecutiveFailures: 2 }).state, 'stale');
    const none = { asOf: null, serverStale: false, lastOkAt: null, consecutiveFailures: 0, now };
    assert.strictEqual(A.alertFreshness(none).state, 'unknown');
    assert.strictEqual(A.alertFreshness({ ...none, restoredUnverified: true }).state, 'stale');
    assert.strictEqual(A.alertFreshness({ ...none, consecutiveFailures: 2 }).state, 'stale');
});

// ---- takeover model ----------------------------------------------------------
test('takeoverModel picks the worst real alert and lists the rest', () => {
    const watch = { id: 'w', event: 'Tornado Watch', severity: 'Severe' };
    const warn = { id: 'a', event: 'Severe Thunderstorm Warning', severity: 'Severe' };
    const emerg = { id: 'e', event: 'Tornado Emergency', severity: 'Extreme' };
    assert.strictEqual(A.takeoverModel([watch]), null);
    const m = A.takeoverModel([watch, warn, emerg]);
    assert.strictEqual(m.primary.id, 'e');
    assert.strictEqual(m.tier, 'emergency');
    assert.deepStrictEqual(m.more.map((a) => a.id), ['a']);
    assert.strictEqual(m.test, false);
});

test('a test alert only gets a TEST-flagged takeover, and never beside a real one', () => {
    const t = { id: 't', event: 'Tornado Warning', severity: 'Severe', synthetic: true };
    const m = A.takeoverModel([t]);
    assert.strictEqual(m.test, true);
    assert.strictEqual(A.takeoverModel([t, { id: 'w', event: 'Tornado Watch' }]), null);
    const real = A.takeoverModel([t, { id: 'r', event: 'Flood Warning', severity: 'Moderate' }]);
    assert.strictEqual(real.test, false);
    assert.deepStrictEqual(real.more, []);
});

test('takeoverSignature is stable for identical content and changes with it', () => {
    const a = { id: '1', event: 'Tornado Warning', expires: 'x', instruction: 'Take cover.' };
    const s1 = A.takeoverSignature(A.takeoverModel([a]));
    assert.strictEqual(s1, A.takeoverSignature(A.takeoverModel([{ ...a }])));
    assert.notStrictEqual(s1, A.takeoverSignature(A.takeoverModel([{ ...a, expires: 'y' }])));
    assert.strictEqual(A.takeoverSignature(null), '');
});

test('instructionSnippet takes the first sentence or ~200 chars', () => {
    assert.strictEqual(A.instructionSnippet('Take cover now. Move to a room.'), 'Take cover now.');
    assert.strictEqual(A.instructionSnippet(''), '');
    const long = A.instructionSnippet('x'.repeat(500));
    assert.ok(long.length <= 200);
    assert.ok(long.endsWith('…'));
});

// ---- small helpers -----------------------------------------------------------
test('safeTimeZone and jitteredDelay', () => {
    assert.strictEqual(A.safeTimeZone('UTC'), 'UTC');
    assert.strictEqual(A.safeTimeZone('Not/AZone'), undefined);
    assert.strictEqual(A.safeTimeZone(''), undefined);
    assert.strictEqual(A.jitteredDelay(30000, 0.1, () => 0), 27000);
    assert.strictEqual(A.jitteredDelay(30000, 0.1, () => 0.999999), 33000);
    assert.strictEqual(A.jitteredDelay(1000, 0.5, () => 0, 900), 900);
});

// ---- cache-busting consistency -----------------------------------------------
test('index.html and sw.js agree on every asset version', () => {
    const root = path.join(__dirname, '..', '..', 'app', 'static');
    const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
    const sw = fs.readFileSync(path.join(root, 'sw.js'), 'utf8');
    for (const asset of ['css/style.css', 'js/alerts-core.js', 'js/app.js']) {
        const re = new RegExp(`${asset.replace(/[./]/g, '\\$&')}\\?v=(\\d+)`);
        const inHtml = html.match(re);
        const inSw = sw.match(re);
        assert.ok(inHtml, `${asset} versioned in index.html`);
        assert.ok(inSw, `${asset} versioned in sw.js`);
        assert.strictEqual(inSw[1], inHtml[1], `${asset} version differs between index.html and sw.js`);
    }
    assert.match(sw, /const CACHE_NAME = 'okonebo-static-v\d+'/);
});
