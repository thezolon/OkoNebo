/*
 * Storm track geometry and wording. Pure: no DOM, no Leaflet, no network.
 *
 * A storm track is a straight-line extrapolation of a radar-tracked cell's
 * current motion. It is drawn as a cone opening in the direction of travel,
 * with a cross-line every 15 minutes. It is an estimate, not an NWS forecast.
 */
(function (root) {
    'use strict';

    const EARTH_RADIUS_KM = 6371;
    const KT_TO_KMH = 1.852;
    const TICK_MINUTES = [15, 30, 45, 60];
    const HALF_ANGLE_DEG = 10;
    const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
    const KIND_TITLE = { rotation: 'Rotating storm', hail: 'Hail core', storm: 'Storm cell' };

    const toRad = (deg) => (deg * Math.PI) / 180;
    const toDeg = (rad) => (rad * 180) / Math.PI;
    const finite = (value) => typeof value === 'number' && Number.isFinite(value);

    // Great-circle destination: [lat, lon] reached from a point on a bearing.
    function destination(lat, lon, bearingDeg, distanceKm) {
        const d = distanceKm / EARTH_RADIUS_KM;
        const b = toRad(bearingDeg);
        const lat1 = toRad(lat);
        const lon1 = toRad(lon);
        const lat2 = Math.asin(Math.sin(lat1) * Math.cos(d) + Math.cos(lat1) * Math.sin(d) * Math.cos(b));
        const lon2 = lon1 + Math.atan2(
            Math.sin(b) * Math.sin(d) * Math.cos(lat1),
            Math.cos(d) - Math.sin(lat1) * Math.sin(lat2),
        );
        return [toDeg(lat2), ((toDeg(lon2) + 540) % 360) - 180];
    }

    function compass(headingDeg) {
        if (!finite(headingDeg)) return '';
        return COMPASS[Math.round((((headingDeg % 360) + 360) % 360) / 22.5) % 16];
    }

    function usable(cell) {
        return !!cell && finite(cell.lat) && finite(cell.lon) && finite(cell.heading_deg)
            && finite(cell.speed_kt) && cell.speed_kt > 0;
    }

    /*
     * The cone and its time marks for one cell, or null if the cell cannot be
     * drawn. Times are measured from the radar scan (`valid`), not from now, so
     * a mark means "the cell reaches here at this clock time".
     */
    function buildTrack(cell, options) {
        if (!usable(cell)) return null;
        const minutes = (options && options.minutes) || TICK_MINUTES;
        const halfAngle = (options && options.halfAngleDeg) || HALF_ANGLE_DEG;
        const scanMs = Date.parse(cell.valid);
        const kmPerMinute = (cell.speed_kt * KT_TO_KMH) / 60;
        const apex = [cell.lat, cell.lon];

        const ticks = minutes.map((m) => {
            // Divide by cos so each cross-line sits at the same distance along
            // the centre line as its minute mark.
            const edgeKm = (kmPerMinute * m) / Math.cos(toRad(halfAngle));
            return {
                minutes: m,
                at: Number.isFinite(scanMs) ? scanMs + m * 60000 : null,
                line: [
                    destination(cell.lat, cell.lon, cell.heading_deg - halfAngle, edgeKm),
                    destination(cell.lat, cell.lon, cell.heading_deg + halfAngle, edgeKm),
                ],
            };
        });
        const last = ticks[ticks.length - 1];
        return {
            id: String(cell.id),
            kind: KIND_TITLE[cell.kind] ? cell.kind : 'storm',
            apex,
            cone: [apex, last.line[0], last.line[1]],
            ticks,
            end: destination(cell.lat, cell.lon, cell.heading_deg, kmPerMinute * last.minutes),
        };
    }

    // Plain-text popup content. Callers must still escape it before inserting as HTML.
    function describe(cell) {
        const kind = KIND_TITLE[cell && cell.kind] ? cell.kind : 'storm';
        const lines = [];
        if (usable(cell)) {
            const mph = finite(cell.speed_mph) ? cell.speed_mph : cell.speed_kt * 1.15078;
            lines.push(`Moving ${compass(cell.heading_deg)} at ${Math.round(mph)} mph`);
        }
        if (cell && cell.tornado_signature === true) lines.push('Radar tornado vortex signature');
        else if (cell && finite(cell.rotation_rank) && cell.rotation_rank >= 5) lines.push(`Rotation detected (strength ${cell.rotation_rank})`);
        if (cell && finite(cell.hail_probability) && cell.hail_probability > 0) {
            const size = finite(cell.hail_size_in) && cell.hail_size_in > 0 ? `, up to ${cell.hail_size_in} in` : '';
            lines.push(`Severe hail ${Math.round(cell.hail_probability)}%${size}`);
        }
        if (cell && finite(cell.max_dbz) && cell.max_dbz > 0) lines.push(`Peak reflectivity ${Math.round(cell.max_dbz)} dBZ`);
        return { title: KIND_TITLE[kind], kind, lines };
    }

    function durationText(minutes) {
        if (!finite(minutes) || minutes < 1) return 'now';
        const whole = Math.round(minutes);
        if (whole < 60) return `${whole} min`;
        const h = Math.floor(whole / 60);
        const m = whole % 60;
        return m ? `${h} h ${m} min` : `${h} h`;
    }

    /*
     * Wording for a cell's closest pass to a monitored location, or null when
     * there is none. `location` is operator-configured text: callers escape it.
     * Past an hour the straight line is rough, and the text says so.
     */
    function describeApproach(approach) {
        if (!approach || !finite(approach.miss_mi) || !finite(approach.eta_min)) return null;
        const where = approach.miss_mi < 1 ? 'under 1 mi' : `about ${Math.round(approach.miss_mi)} mi`;
        const when = approach.eta_min < 1 ? 'now' : `in about ${durationText(approach.eta_min)}`;
        const low = approach.confidence === 'low';
        return {
            location: String(approach.location || 'your location'),
            where,
            when,
            low,
            caveat: low ? 'Rough: storms rarely hold a straight line this long.' : '',
        };
    }

    // Changes only when what is drawn changes; lets the map skip a rebuild.
    function signature(cells) {
        return (Array.isArray(cells) ? cells : [])
            .map((c) => `${c.id}|${c.valid}|${c.kind}|${c.lat}|${c.lon}|${c.heading_deg}|${c.speed_kt}|${c.approach ? `${c.approach.location}:${c.approach.miss_mi}:${c.approach.eta_min}` : ''}`)
            .join('\n');
    }

    // Below this Leaflet zoom, ordinary storm cells are left off the map.
    const ORDINARY_CELL_MIN_ZOOM = 8;

    /*
     * Which cells to draw at a zoom. Rotating and hail cells, and any cell
     * heading for a monitored location, are always drawn; ordinary storm cells
     * only from ORDINARY_CELL_MIN_ZOOM. An unknown zoom draws everything.
     * `hiddenCount` lets the legend say what was left out.
     */
    function visibleCells(cells, zoom) {
        const list = Array.isArray(cells) ? cells.filter((c) => !!c && typeof c === 'object') : [];
        if (!finite(zoom) || zoom >= ORDINARY_CELL_MIN_ZOOM) return { visible: list, hiddenCount: 0 };
        const visible = list.filter((c) => c.kind === 'rotation' || c.kind === 'hail' || !!c.approach);
        return { visible, hiddenCount: list.length - visible.length };
    }

    function hiddenNote(hiddenCount) {
        if (!finite(hiddenCount) || hiddenCount < 1) return '';
        return `${hiddenCount} weaker ${hiddenCount === 1 ? 'cell' : 'cells'} hidden. Zoom in to see ${hiddenCount === 1 ? 'it' : 'them'}.`;
    }

    const OkoTracks = { destination, compass, buildTrack, describe, describeApproach, durationText, signature, visibleCells, hiddenNote, ORDINARY_CELL_MIN_ZOOM, TICK_MINUTES, HALF_ANGLE_DEG };
    root.OkoTracks = OkoTracks;
    if (typeof module !== 'undefined' && module.exports) module.exports = OkoTracks;
})(globalThis);
