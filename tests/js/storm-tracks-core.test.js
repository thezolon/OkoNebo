'use strict';
const test = require('node:test');
const assert = require('node:assert');
const OkoTracks = require('../../app/static/js/storm-tracks-core.js');

const cell = (extra = {}) => ({
    id: 'AAA-A1', lat: 40, lon: -90, heading_deg: 90, speed_kt: 30, speed_mph: 34.5, kind: 'storm',
    max_dbz: 55, hail_probability: 0, hail_size_in: 0, tornado_signature: false, rotation_rank: 0,
    valid: '2026-01-01T00:00:00Z', ...extra,
});
const near = (a, b, tol) => assert.ok(Math.abs(a - b) <= tol, `${a} not within ${tol} of ${b}`);

test('destination: one degree of latitude is about 111 km due north', () => {
    const [lat, lon] = OkoTracks.destination(40, -90, 0, 111.195);
    near(lat, 41, 0.001);
    near(lon, -90, 0.001);
});

test('destination: heading east increases longitude and keeps latitude', () => {
    const [lat, lon] = OkoTracks.destination(40, -90, 90, 50);
    near(lat, 40, 0.01);
    assert.ok(lon > -90);
});

test('destination: wraps across the antimeridian', () => {
    const [, lon] = OkoTracks.destination(0, 179.9, 90, 50);
    assert.ok(lon < -179 && lon >= -180);
});

test('buildTrack: cone opens in the direction of travel', () => {
    const t = OkoTracks.buildTrack(cell({ heading_deg: 45 }));
    assert.ok(t.end[0] > 40 && t.end[1] > -90, 'a north-east heading ends north and east of the cell');
    const south = OkoTracks.buildTrack(cell({ heading_deg: 180 }));
    assert.ok(south.end[0] < 40);
    near(south.end[1], -90, 0.001);
});

test('buildTrack: 30 kt for 60 minutes ends 55.6 km away', () => {
    const t = OkoTracks.buildTrack(cell({ heading_deg: 0 }));
    near((t.end[0] - 40) * 111.195, 55.56, 0.1);
});

test('buildTrack: four marks, 15 minutes apart, timed from the radar scan', () => {
    const t = OkoTracks.buildTrack(cell());
    assert.deepStrictEqual(t.ticks.map((k) => k.minutes), [15, 30, 45, 60]);
    assert.strictEqual(t.ticks[0].at, Date.parse('2026-01-01T00:15:00Z'));
    assert.strictEqual(t.ticks[3].at, Date.parse('2026-01-01T01:00:00Z'));
    assert.strictEqual(t.cone.length, 3);
    assert.deepStrictEqual(t.cone[0], [40, -90]);
    assert.deepStrictEqual(t.cone[1], t.ticks[3].line[0]);
});

test('buildTrack: each mark straddles the centre line and widens with time', () => {
    const t = OkoTracks.buildTrack(cell({ heading_deg: 90 }));
    const width = (k) => Math.abs(k.line[0][0] - k.line[1][0]);
    for (const k of t.ticks) assert.ok(k.line[0][0] > 40 && k.line[1][0] < 40);
    assert.ok(width(t.ticks[3]) > width(t.ticks[0]) * 3.5);
});

test('buildTrack: cells that cannot be drawn return null', () => {
    for (const bad of [null, {}, cell({ speed_kt: 0 }), cell({ lat: 'x' }), cell({ heading_deg: NaN }), cell({ lon: undefined })]) {
        assert.strictEqual(OkoTracks.buildTrack(bad), null);
    }
});

test('buildTrack: unknown kind falls back to storm; bad scan time gives null mark times', () => {
    const t = OkoTracks.buildTrack(cell({ kind: '<script>', valid: 'nope' }));
    assert.strictEqual(t.kind, 'storm');
    assert.strictEqual(t.ticks[0].at, null);
});

test('compass', () => {
    assert.strictEqual(OkoTracks.compass(0), 'N');
    assert.strictEqual(OkoTracks.compass(45), 'NE');
    assert.strictEqual(OkoTracks.compass(359), 'N');
    assert.strictEqual(OkoTracks.compass(-90), 'W');
    assert.strictEqual(OkoTracks.compass('x'), '');
});

test('describe: motion, hazards and title by kind', () => {
    const plain = OkoTracks.describe(cell({ heading_deg: 45 }));
    assert.strictEqual(plain.title, 'Storm cell');
    assert.deepStrictEqual(plain.lines, ['Moving NE at 35 mph', 'Peak reflectivity 55 dBZ']);

    const hail = OkoTracks.describe(cell({ kind: 'hail', hail_probability: 90, hail_size_in: 1.5 }));
    assert.strictEqual(hail.title, 'Hail core');
    assert.ok(hail.lines.includes('Severe hail 90%, up to 1.5 in'));

    const rot = OkoTracks.describe(cell({ kind: 'rotation', rotation_rank: 6 }));
    assert.strictEqual(rot.title, 'Rotating storm');
    assert.ok(rot.lines.includes('Rotation detected (strength 6)'));

    const tvs = OkoTracks.describe(cell({ kind: 'rotation', rotation_rank: 6, tornado_signature: true }));
    assert.ok(tvs.lines.includes('Radar tornado vortex signature'));
    assert.ok(!tvs.lines.some((l) => l.startsWith('Rotation detected')));
});

test('describe: never echoes non-numeric fields', () => {
    const d = OkoTracks.describe(cell({ kind: '<b>', max_dbz: '<img>', hail_probability: 'x', rotation_rank: '9' }));
    assert.strictEqual(d.title, 'Storm cell');
    assert.ok(!JSON.stringify(d).includes('<'));
});

test('describeApproach: distance, time and a caveat past an hour', () => {
    const soon = OkoTracks.describeApproach({ location: 'Home', miss_mi: 1.8, eta_min: 25, confidence: 'fair' });
    assert.deepStrictEqual(soon, { location: 'Home', where: 'about 2 mi', when: 'in about 25 min', low: false, caveat: '' });
    const later = OkoTracks.describeApproach({ location: 'Home', miss_mi: 0.4, eta_min: 119, confidence: 'low' });
    assert.strictEqual(later.where, 'under 1 mi');
    assert.strictEqual(later.when, 'in about 1 h 59 min');
    assert.ok(later.low && later.caveat.startsWith('Rough'));
    assert.strictEqual(OkoTracks.describeApproach({ location: 'Home', miss_mi: 3, eta_min: 0 }).when, 'now');
    assert.strictEqual(OkoTracks.describeApproach({ miss_mi: 3, eta_min: 10 }).location, 'your location');
});

test('describeApproach: nothing to say without numbers', () => {
    for (const bad of [null, undefined, {}, { miss_mi: 'x', eta_min: 5 }, { miss_mi: 2 }]) {
        assert.strictEqual(OkoTracks.describeApproach(bad), null);
    }
});

test('durationText', () => {
    assert.strictEqual(OkoTracks.durationText(0), 'now');
    assert.strictEqual(OkoTracks.durationText(59), '59 min');
    assert.strictEqual(OkoTracks.durationText(60), '1 h');
    assert.strictEqual(OkoTracks.durationText(135), '2 h 15 min');
});

test('signature: stable for the same cells, changes when one moves', () => {
    const a = [cell(), cell({ id: 'AAA-B2', lat: 41 })];
    assert.strictEqual(OkoTracks.signature(a), OkoTracks.signature(a.map((c) => ({ ...c }))));
    assert.notStrictEqual(OkoTracks.signature(a), OkoTracks.signature([cell({ lat: 40.1 }), a[1]]));
    assert.strictEqual(OkoTracks.signature(null), '');
});

test('visibleCells: rotation and hail are drawn at every zoom', () => {
    const cells = [cell({ id: 'r', kind: 'rotation' }), cell({ id: 'h', kind: 'hail' })];
    [0, 3, 7, 8, 12].forEach((z) => {
        const out = OkoTracks.visibleCells(cells, z);
        assert.deepStrictEqual(out.visible.map((c) => c.id), ['r', 'h']);
        assert.strictEqual(out.hiddenCount, 0);
    });
});

test('visibleCells: a storm heading for a monitored location is always drawn', () => {
    const cells = [cell({ id: 'a', approach: { location: 'Home', miss_mi: 2, eta_min: 20 } }), cell({ id: 'b' })];
    const out = OkoTracks.visibleCells(cells, 5);
    assert.deepStrictEqual(out.visible.map((c) => c.id), ['a']);
    assert.strictEqual(out.hiddenCount, 1);
});

test('visibleCells: ordinary storms hidden below the threshold, drawn at it', () => {
    const cells = [cell({ id: 'a' }), cell({ id: 'b' })];
    assert.strictEqual(OkoTracks.ORDINARY_CELL_MIN_ZOOM, 8);
    const below = OkoTracks.visibleCells(cells, 7);
    assert.strictEqual(below.visible.length, 0);
    assert.strictEqual(below.hiddenCount, 2);
    assert.strictEqual(OkoTracks.visibleCells(cells, 7.9).hiddenCount, 2);
    const at = OkoTracks.visibleCells(cells, 8);
    assert.strictEqual(at.visible.length, 2);
    assert.strictEqual(at.hiddenCount, 0);
});

test('visibleCells: unknown zoom draws everything', () => {
    const cells = [cell({ id: 'a' }), cell({ id: 'b' })];
    [undefined, null, NaN, 'x'].forEach((z) => {
        const out = OkoTracks.visibleCells(cells, z);
        assert.strictEqual(out.visible.length, 2);
        assert.strictEqual(out.hiddenCount, 0);
    });
});

test('visibleCells: bad input and missing kind', () => {
    assert.deepStrictEqual(OkoTracks.visibleCells(null, 5), { visible: [], hiddenCount: 0 });
    assert.deepStrictEqual(OkoTracks.visibleCells('nope', 5), { visible: [], hiddenCount: 0 });
    assert.deepStrictEqual(OkoTracks.visibleCells({}, 5), { visible: [], hiddenCount: 0 });
    const out = OkoTracks.visibleCells([null, cell({ id: 'k', kind: undefined }), cell({ id: 'r', kind: 'rotation' })], 5);
    assert.deepStrictEqual(out.visible.map((c) => c.id), ['r']);
    assert.strictEqual(out.hiddenCount, 1);
});

test('visibleCells: filtering changes the signature so crossing the threshold redraws', () => {
    const cells = [cell({ id: 'a' }), cell({ id: 'r', kind: 'rotation' })];
    const low = OkoTracks.signature(OkoTracks.visibleCells(cells, 6).visible);
    const high = OkoTracks.signature(OkoTracks.visibleCells(cells, 9).visible);
    assert.notStrictEqual(low, high);
});

test('hiddenNote: wording and empty cases', () => {
    assert.strictEqual(OkoTracks.hiddenNote(0), '');
    assert.strictEqual(OkoTracks.hiddenNote(undefined), '');
    assert.strictEqual(OkoTracks.hiddenNote(1), '1 weaker cell hidden. Zoom in to see it.');
    assert.strictEqual(OkoTracks.hiddenNote(12), '12 weaker cells hidden. Zoom in to see them.');
});
