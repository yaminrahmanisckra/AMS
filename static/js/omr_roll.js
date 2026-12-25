/*
 * Reads the roll bubble grid on Part 1 of an answer-script cover.
 *
 * No AI: the QR corners (from BarcodeDetector) locate the page, the four
 * solid squares around the grid fix the perspective, and each bubble's
 * darkness is measured. The layout (mm from the page's top-left corner)
 * comes from ROLL_GRID_LAYOUT in blueprints/admission_exam/script_cover.py.
 *
 *   AMSOmr.read(imageData, qrCorners, layout)
 *     -> { digits: '0142' or null, columns: [{state, value, darkness}], reason }
 */
(function (root) {
    'use strict';

    // Column decision thresholds (darkness 0 = paper, 1 = printed black).
    var FILLED = 0.32;
    var MARGIN = 0.15;
    var EMPTY = 0.18;

    // --- Geometry ---------------------------------------------------------
    // Homography mapping src[i] -> dst[i] for 4 point pairs (solved 8x8 system).
    function homography(src, dst) {
        var A = [], b = [];
        for (var i = 0; i < 4; i++) {
            var x = src[i][0], y = src[i][1], u = dst[i][0], v = dst[i][1];
            A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.push(u);
            A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); b.push(v);
        }
        var h = solve(A, b);
        if (!h) return null;
        h.push(1);
        return h;
    }

    function solve(A, b) {
        var n = b.length, M = A.map(function (row, i) { return row.concat([b[i]]); });
        for (var c = 0; c < n; c++) {
            var p = c;
            for (var r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
            if (Math.abs(M[p][c]) < 1e-12) return null;
            var t = M[c]; M[c] = M[p]; M[p] = t;
            for (r = 0; r < n; r++) {
                if (r === c) continue;
                var f = M[r][c] / M[c][c];
                for (var k = c; k <= n; k++) M[r][k] -= f * M[c][k];
            }
        }
        return M.map(function (row, i) { return row[n] / row[i]; });
    }

    function apply(h, x, y) {
        var w = h[6] * x + h[7] * y + h[8];
        return [(h[0] * x + h[1] * y + h[2]) / w, (h[3] * x + h[4] * y + h[5]) / w];
    }

    function dist(a, b) { return Math.hypot(a[0] - b[0], a[1] - b[1]); }

    // Best rotation + scale + shift mapping src -> dst (least squares). Used to
    // predict the squares from the QR: the QR corners the browser reports are a
    // few pixels off, and a full homography would magnify that far from the QR.
    function similarity(src, dst) {
        var n = src.length, ms = [0, 0], md = [0, 0], i;
        for (i = 0; i < n; i++) { ms[0] += src[i][0] / n; ms[1] += src[i][1] / n; md[0] += dst[i][0] / n; md[1] += dst[i][1] / n; }
        var re = 0, im = 0, norm = 0;
        for (i = 0; i < n; i++) {
            var sx = src[i][0] - ms[0], sy = src[i][1] - ms[1], dx = dst[i][0] - md[0], dy = dst[i][1] - md[1];
            re += dx * sx + dy * sy; im += dy * sx - dx * sy; norm += sx * sx + sy * sy;
        }
        var a = re / norm, b = im / norm;
        return function (x, y) {
            var sx = x - ms[0], sy = y - ms[1];
            return [md[0] + a * sx - b * sy, md[1] + b * sx + a * sy];
        };
    }

    // --- Image ------------------------------------------------------------
    function grayImage(imageData) {
        var d = imageData.data, n = imageData.width * imageData.height;
        var g = new Uint8ClampedArray(n);
        for (var i = 0, j = 0; i < n; i++, j += 4) {
            g[i] = (d[j] * 77 + d[j + 1] * 150 + d[j + 2] * 29) >> 8;
        }
        return { w: imageData.width, h: imageData.height, g: g };
    }

    function pixel(img, x, y) {
        x = Math.round(x); y = Math.round(y);
        if (x < 0 || y < 0 || x >= img.w || y >= img.h) return -1;
        return img.g[y * img.w + x];
    }

    function otsu(values) {
        var hist = new Array(256).fill(0);
        values.forEach(function (v) { hist[v]++; });
        var total = values.length, sum = 0, i;
        for (i = 0; i < 256; i++) sum += i * hist[i];
        var sumB = 0, wB = 0, best = 0, threshold = 127;
        for (i = 0; i < 256; i++) {
            wB += hist[i];
            if (!wB) continue;
            var wF = total - wB;
            if (!wF) break;
            sumB += i * hist[i];
            var mB = sumB / wB, mF = (sum - sumB) / wF;
            var between = wB * wF * (mB - mF) * (mB - mF);
            if (between > best) { best = between; threshold = i; }
        }
        return threshold;
    }

    // Find the solid square near `guess` (pixels). `pxPerMm` sets the search
    // window and the expected size. Returns {center, white, black} or null.
    function findFiducial(img, guess, pxPerMm, sizeMm) {
        var half = Math.round(13 * pxPerMm);
        var x0 = Math.round(guess[0]) - half, y0 = Math.round(guess[1]) - half, side = half * 2 + 1;
        if (guess[0] < 0 || guess[1] < 0 || guess[0] >= img.w || guess[1] >= img.h) return null;
        var values = new Array(side * side), inside = [];
        for (var y = 0; y < side; y++) {
            for (var x = 0; x < side; x++) {
                var v = pixel(img, x0 + x, y0 + y);
                values[y * side + x] = v;
                if (v >= 0) inside.push(v);
            }
        }
        if (inside.length < values.length / 3) return null;
        // Outside the frame: the window's typical (paper) brightness, so a dark
        // photo is not split against pure white.
        inside.sort(function (a, b) { return a - b; });
        var paper = inside[Math.floor(inside.length * 0.75)];
        for (var j = 0; j < values.length; j++) if (values[j] < 0) values[j] = paper;
        var t = otsu(values);
        var seen = new Uint8Array(side * side);
        var expected = sizeMm * sizeMm * pxPerMm * pxPerMm;
        var best = null, bestScore = Infinity;
        for (var start = 0; start < values.length; start++) {
            if (seen[start] || values[start] > t) continue;
            // Flood fill one dark component.
            var stack = [start], area = 0, sx = 0, sy = 0, minX = side, maxX = 0, minY = side, maxY = 0;
            seen[start] = 1;
            while (stack.length) {
                var p = stack.pop(), px = p % side, py = (p - px) / side;
                area++; sx += px; sy += py;
                if (px < minX) minX = px; if (px > maxX) maxX = px;
                if (py < minY) minY = py; if (py > maxY) maxY = py;
                var nb = [p - 1, p + 1, p - side, p + side];
                for (var k = 0; k < 4; k++) {
                    var q = nb[k];
                    if (q < 0 || q >= values.length || seen[q] || values[q] > t) continue;
                    if ((k === 0 && px === 0) || (k === 1 && px === side - 1)) continue;
                    seen[q] = 1; stack.push(q);
                }
            }
            var bw = maxX - minX + 1, bh = maxY - minY + 1;
            var ratio = area / expected, aspect = bw / bh, fill = area / (bw * bh);
            // A solid square: about the expected area (even an overfilled bubble is under 0.7 of it),
            // compact (fill >= 0.45 allows a square turned 45 degrees).
            if (ratio < 0.7 || ratio > 1.9 || aspect < 0.6 || aspect > 1.65 || fill < 0.45) continue;
            var cx = sx / area, cy = sy / area;
            var score = Math.hypot(cx - half, cy - half) + Math.abs(Math.log(ratio)) * half;
            if (score < bestScore) { bestScore = score; best = [x0 + cx, y0 + cy]; }
        }
        if (!best) return null;
        var dark = [], light = [];
        values.forEach(function (v) { (v <= t ? dark : light).push(v); });
        dark.sort(function (a, b) { return a - b; });
        light.sort(function (a, b) { return a - b; });
        return {
            center: best,
            black: dark[Math.floor(dark.length * 0.5)],
            white: light[Math.floor(light.length * 0.75)]
        };
    }

    // --- Reading ----------------------------------------------------------
    function read(imageData, qrCorners, layout) {
        var fail = function (reason) { return { digits: null, columns: [], reason: reason }; };
        if (!layout || !qrCorners || qrCorners.length !== 4) return fail('no-qr');
        var img = grayImage(imageData);
        var qr = qrCorners.map(function (p) { return [p.x, p.y]; });
        var known = layout.qr.slice(), seen = qr.slice();
        var predict = similarity(known, seen);
        var qrSideMm = dist(layout.qr[0], layout.qr[1]);
        var pxPerMm = (dist(qr[0], qr[1]) + dist(qr[1], qr[2]) + dist(qr[2], qr[3]) + dist(qr[3], qr[0])) / 4 / qrSideMm;
        if (pxPerMm < 2.5) return fail('too-far');

        // Find the squares nearest the QR first; each one found refines the
        // prediction for the next (the grid may be far from the QR).
        var qrCentre = [(layout.qr[0][0] + layout.qr[2][0]) / 2, (layout.qr[0][1] + layout.qr[2][1]) / 2];
        var order = [0, 1, 2, 3].sort(function (a, b) {
            return dist(layout.fiducials[a], qrCentre) - dist(layout.fiducials[b], qrCentre);
        });
        var found = [];
        for (var n = 0; n < 4; n++) {
            var i = order[n];
            var guess = predict(layout.fiducials[i][0], layout.fiducials[i][1]);
            var f = findFiducial(img, guess, pxPerMm, layout.fiducial_size);
            if (!f) return fail('no-marks');
            found[i] = f;
            known.push(layout.fiducials[i]);
            seen.push(f.center);
            predict = similarity(known, seen);
        }
        var h2 = homography(layout.fiducials, found.map(function (f) { return f.center; }));
        if (!h2) return fail('marks-geometry');
        var white = found.reduce(function (s, f) { return s + f.white; }, 0) / 4;
        var black = found.reduce(function (s, f) { return s + f.black; }, 0) / 4;
        if (white - black < 40) return fail('low-contrast');
        // Paper and ink levels at a point: blended from the four squares, so a
        // shadow over part of the grid does not darken the other part.
        var fid = layout.fiducials;
        function level(key, xMm, yMm) {
            var u = (xMm - fid[0][0]) / (fid[1][0] - fid[0][0]);
            var v = (yMm - fid[0][1]) / (fid[3][1] - fid[0][1]);
            u = u < 0 ? 0 : (u > 1 ? 1 : u);
            v = v < 0 ? 0 : (v > 1 ? 1 : v);
            return (1 - u) * (1 - v) * found[0][key] + u * (1 - v) * found[1][key] +
                u * v * found[2][key] + (1 - u) * v * found[3][key];
        }

        // Sample points inside the inner circle of each bubble (mm offsets).
        var offsets = [], r = layout.sample_r, step = r / 2;
        for (var dy = -r; dy <= r + 1e-9; dy += step) {
            for (var dx = -r; dx <= r + 1e-9; dx += step) {
                if (dx * dx + dy * dy <= r * r) offsets.push([dx, dy]);
            }
        }
        function darkness(xMm, yMm) {
            var sum = 0, n = 0;
            offsets.forEach(function (o) {
                var p = apply(h2, xMm + o[0], yMm + o[1]);
                var v = pixel(img, p[0], p[1]);
                if (v >= 0) { sum += v; n++; }
            });
            if (!n) return 0;
            var w = level('white', xMm, yMm), k = level('black', xMm, yMm);
            if (w - k < 20) { w = white; k = black; }
            var d = (w - sum / n) / (w - k);
            return d < 0 ? 0 : (d > 1 ? 1 : d);
        }

        var columns = layout.columns.map(function (xMm) {
            var marks = layout.rows.map(function (yMm) { return darkness(xMm, yMm); });
            var order = marks.map(function (d, digit) { return [d, digit]; }).sort(function (a, b) { return b[0] - a[0]; });
            var top = order[0], second = order[1];
            if (top[0] < EMPTY) return { state: 'blank', value: null, darkness: marks };
            if (top[0] >= FILLED && top[0] - second[0] >= MARGIN) return { state: 'digit', value: top[1], darkness: marks };
            return { state: 'unclear', value: null, darkness: marks };
        });

        if (columns.some(function (c) { return c.state === 'unclear'; })) {
            return { digits: null, columns: columns, reason: 'unclear' };
        }
        var states = columns.map(function (c) { return c.state === 'digit' ? 'd' : 'b'; }).join('');
        var run = states.match(/^b*(d+)b*$/);
        if (!run) return { digits: null, columns: columns, reason: states.indexOf('d') < 0 ? 'empty' : 'gap' };
        var digits = columns.filter(function (c) { return c.state === 'digit'; })
            .map(function (c) { return String(c.value); }).join('');
        return { digits: digits, columns: columns, reason: 'ok' };
    }

    root.AMSOmr = { read: read, _homography: homography, _apply: apply };
})(typeof window !== 'undefined' ? window : this);
