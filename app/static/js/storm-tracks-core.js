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

    // Changes only when what is drawn changes; lets the map skip a rebuild.
    function signature(cells) {
        return (Array.isArray(cells) ? cells : [])
            .map((c) => `${c.id}|${c.valid}|${c.kind}|${c.lat}|${c.lon}|${c.heading_deg}|${c.speed_kt}`)
            .join('\n');
    }

    const OkoTracks = { destination, compass, buildTrack, describe, signature, TICK_MINUTES, HALF_ANGLE_DEG };
    root.OkoTracks = OkoTracks;
    if (typeof module !== 'undefined' && module.exports) module.exports = OkoTracks;
})(globalThis);
