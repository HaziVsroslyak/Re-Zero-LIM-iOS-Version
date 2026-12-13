// Automated Headless-Chrome Visual Gap Auditor (RGB + Chroma + Structural).
//
// Plays every line of matching sections in the real PixiJS/Live2D viewer (fast snap at
// t + 1.0 s), aligns against the pre-decoded recording frame in archive/frames/<video>.pack
// (with FIT_ZOOMS framing compensation and 0N_ video color-range compensation), and flags:
//   - scene_diff : low RGB structural correlation on scene (wrong BG/CG, stray VFX, missing/extra card on CG)
//   - tint_diff  : high RGB chroma/luma shift on outer background strips (sepia/evening/negative dropout)
//   - bubble_diff: high RGB/luma shift on speech bubble (wrong panel type: monster vs chara vs system)
//   - card_diff  : low RGB correlation on center card/face (wrong character, outfit, or expression)
//
// Usage:
//   node viewer/tools/audit_av_video.mjs --prefix ch006 --out <path.json> [--workers 4] [--port 5197]

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright-core');

const TOOLS = path.dirname(fileURLToPath(import.meta.url));
const VIEWER = path.resolve(TOOLS, '..');
const ROOT = path.resolve(VIEWER, '..');
const FRAMES_DIR = path.join(ROOT, 'archive', 'frames');

const args = process.argv.slice(2);
const opt = (name, d) => (args.includes(name) ? args[args.indexOf(name) + 1] : d);
const prefix = opt('--prefix', 'ch');
const outPath = opt('--out', path.join(ROOT, 'audit_video.json'));
const workers = Math.max(1, +opt('--workers', 6));
const port = +opt('--port', 5197);

const scDir = path.join(VIEWER, 'public', 'data', 'scenario');
const sections = fs.readdirSync(scDir)
  .filter(f => f.startsWith(prefix) && f.endsWith('.json') && !f.endsWith('.videos.json') && /^ch\d+_s\d+\.json$/.test(f))
  .sort();

console.log(`Visual audit: ${sections.length} sections (${prefix}) across ${workers} workers on port ${port}`);

// In-process HTTP server serving viewer/dist, viewer/public, and /frames/<vid>?t=<sec> from archive/frames/*.pack
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.png': 'image/png', '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
  '.ogg': 'audio/ogg', '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.webm': 'video/webm',
  '.mp4': 'video/mp4', '.fnt': 'text/xml; charset=utf-8', '.xml': 'text/xml; charset=utf-8',
  '.wasm': 'application/wasm', '.moc3': 'application/octet-stream',
};
const STATIC_DIRS = [path.join(VIEWER, 'dist'), path.join(VIEWER, 'public')];
const packCache = new Map();
function getFrameBuf(vid, tSec) {
  if (!packCache.has(vid)) {
    const mp = path.join(FRAMES_DIR, `${vid}.json`);
    const pp = path.join(FRAMES_DIR, `${vid}.pack`);
    if (!fs.existsSync(mp) || !fs.existsSync(pp)) { packCache.set(vid, null); return null; }
    const meta = JSON.parse(fs.readFileSync(mp, 'utf8'));
    const ks = Object.keys(meta.frames).map(Number).sort((a, b) => a - b);
    packCache.set(vid, { fps: meta.fps, frames: meta.frames, ks, fd: fs.openSync(pp, 'r') });
  }
  const p = packCache.get(vid);
  if (!p || !p.ks.length) return null;
  const target = Math.floor(tSec * p.fps);
  // Binary search closest frame
  let lo = 0, hi = p.ks.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (p.ks[mid] < target) lo = mid + 1; else hi = mid;
  }
  let best = p.ks[lo];
  if (lo > 0 && Math.abs(p.ks[lo - 1] - target) < Math.abs(best - target)) best = p.ks[lo - 1];
  if (Math.abs(best - target) > Math.ceil(1.8 * p.fps)) return null;
  const [off, len] = p.frames[String(best)];
  const buf = Buffer.allocUnsafe(len);
  fs.readSync(p.fd, buf, 0, len, off);
  return buf;
}

const server = http.createServer((req, res) => {
  const u = new URL(req.url, `http://127.0.0.1:${port}`);
  if (u.pathname.startsWith('/frames/')) {
    const vid = decodeURIComponent(u.pathname.slice('/frames/'.length));
    const t = parseFloat(u.searchParams.get('t') || '0');
    const buf = getFrameBuf(vid, t);
    if (!buf) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'Content-Type': 'image/jpeg', 'Content-Length': buf.length });
    return res.end(buf);
  }
  let rel = decodeURIComponent(u.pathname);
  if (rel === '/' || rel === '') rel = '/index.html';
  rel = rel.replace(/^\/+/, '');
  for (const base of STATIC_DIRS) {
    const full = path.resolve(base, rel);
    if (!full.startsWith(base + path.sep) && full !== base) continue;
    try {
      if (fs.statSync(full).isFile()) {
        const buf = fs.readFileSync(full);
        res.writeHead(200, { 'Content-Type': MIME[path.extname(full).toLowerCase()] || 'application/octet-stream', 'Content-Length': buf.length });
        return res.end(buf);
      }
    } catch {}
  }
  res.writeHead(404); res.end();
});

async function waitServer() {
  await new Promise(resolve => server.listen(port, '127.0.0.1', resolve));
}

async function runWorker(browser, workerId, secList) {
  const page = await browser.newPage({ viewport: { width: 1080, height: 1080 } });
  await page.goto(`http://127.0.0.1:${port}/?dev`, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => window.viewer && window.viewer.player && window.viewer.player.gui, { timeout: 30000 });

  const allRows = [];
  for (const secFile of secList) {
    const t0 = Date.now();
    const rows = await page.evaluate(async ({ secFile }) => {
      const { app, stage, player } = window.viewer;
      const idx = await (await fetch('/data/index.json')).json();
      const allSecs = (idx.chapters || idx).flatMap(c => c.sections || [c]);
      const sec = allSecs.find(s => s.file === secFile) || { id: 0, file: secFile, scenes: [] };
      const lines = await (await fetch(`/data/scenario/${secFile}`)).json();

      // Downsample canvas helper (128 x 160 RGB)
      const CW = 128, CH = 160;
      const cV = document.createElement('canvas'); cV.width = CW; cV.height = CH;
      const gV = cV.getContext('2d', { willReadFrequently: true });
      const cR = document.createElement('canvas'); cR.width = CW; cR.height = CH;
      const gR = cR.getContext('2d', { willReadFrequently: true });

      const FIT_ZOOMS = [0.95, 1.0, 1.05, 1 / 0.9, 1.18];
      const zoomed = ([x0, y0, x1, y1], z) => [0.5 + (x0 - 0.5) * z, 0.5 + (y0 - 0.5) * z, 0.5 + (x1 - 0.5) * z, 0.5 + (y1 - 0.5) * z];

      function rgbCorr(a, b, [x0, y0, x1, y1]) {
        const xa = Math.floor(x0 * CW), xb = Math.ceil(x1 * CW), ya = Math.floor(y0 * CH), yb = Math.ceil(y1 * CH);
        const n = (xb - xa) * (yb - ya);
        if (n <= 0) return { r: 1, mae: 0, da: 0, db: 0, dl: 0, varA: 0, varB: 0 };
        let ma = [0, 0, 0], mb = [0, 0, 0], mae = 0;
        for (let y = ya; y < yb; y++) for (let x = xa; x < xb; x++) {
          const i = (y * CW + x) * 4;
          for (let c = 0; c < 3; c++) {
            ma[c] += a[i + c]; mb[c] += b[i + c];
            mae += Math.abs(a[i + c] - b[i + c]);
          }
        }
        for (let c = 0; c < 3; c++) { ma[c] /= n; mb[c] /= n; }
        mae /= (n * 3);
        let sab = 0, saa = 0, sbb = 0;
        for (let y = ya; y < yb; y++) for (let x = xa; x < xb; x++) {
          const i = (y * CW + x) * 4;
          for (let c = 0; c < 3; c++) {
            const p = a[i + c] - ma[c], q = b[i + c] - mb[c];
            sab += p * q; saa += p * p; sbb += q * q;
          }
        }
        const varA = saa / (n * 3), varB = sbb / (n * 3);
        const r = (varA < 25 && varB < 25) ? (mae < 25 ? 1 : 0) : (sab / (Math.sqrt(saa * sbb) || 1));
        // Chroma shift: delta(R-G), delta(B-G), delta(Luma)
        const da = (ma[0] - ma[1]) - (mb[0] - mb[1]);
        const db = (ma[2] - ma[1]) - (mb[2] - mb[1]);
        const dl = (0.299 * ma[0] + 0.587 * ma[1] + 0.114 * ma[2]) - (0.299 * mb[0] + 0.587 * mb[1] + 0.114 * mb[2]);
        return { r, mae, da, db, dl, varA, varB, ma, mb };
      }

      // Load frame pack index per video via /frames/<vid>?t=<t>
      async function fetchFrame(vid, t) {
        const resp = await fetch(`/frames/${encodeURIComponent(vid)}?t=${(t + 1.0).toFixed(3)}`);
        if (!resp.ok) return null;
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        try {
          const img = new Image();
          await new Promise((res, rej) => { img.onload = res; img.onerror = rej; img.src = url; });
          return img;
        } finally { URL.revokeObjectURL(url); }
      }

      // Walk lines in section order (using graph order starting at lines[0], then any unvisited branches)
      const byId = new Map(lines.map(x => [x.scenario_id, x]));
      const order = [];
      const seen = new Set();
      const dfs = id => {
        const stack = [id];
        while (stack.length) {
          const cur = stack.pop();
          if (!cur || seen.has(cur) || !byId.has(cur)) continue;
          seen.add(cur);
          const l = byId.get(cur);
          order.push(l);
          const bs = l.branch_list || [];
          for (let i = bs.length - 1; i >= 0; i--) {
            const tr = bs[i]?.transition_list?.[0];
            if (tr && tr.next_scenario_label !== 'FINISH') stack.push(tr.next_scenario_id);
          }
        }
      };
      if (lines.length) dfs(lines[0].scenario_id);
      for (const l of lines) if (!seen.has(l.scenario_id)) dfs(l.scenario_id);

      // Render each line cleanly through Stage + Player's state without waiting on typewriter/audio!
      player.stop();
      player.section = sec;
      player.byId = byId;
      player.timeScale = 5;
      player.textOption = 2; // instant text
      player.auto = false;
      stage.setBackground(null);
      stage.setProfile?.(null);
      stage.setEffect(null);
      stage.clearFx();

      const out = [];
      const parseCmds = cell => (cell || '').split(/<br>|[\r\n]+/).map(s => s.trim()).filter(Boolean).map(s => s.split(',').map(x => x.trim()));

      for (const line of order) {
        if (line.video) continue;
        // Apply per-line profileset & playfxstate/playfx matching player.js exactly
        let prof = null;
        let eff = null;
        for (const cell of (line.command || [])) {
          for (const a of parseCmds(cell)) {
            if (a[0] === 'profileset') {
              const p = (a[1] || '').trim().toLowerCase();
              prof = (!p || p === 'off' || p === 'default') ? null : p;
            } else if (a[0] === 'playfxstate') {
              const name = (a[1] || '').trim(), n = Number(a[2]);
              if (/^adv_ef_(black_fog|white_fog0[1-3]|invisible_(big_)?dark_smoke)$/.test(name) && Number.isFinite(n)) {
                eff = `${name}:${n === 1 ? 'b' : 'a'}`;
              }
            } else if (a[0] === 'playfx') {
              const name = (a[1] || '').trim();
              if (/^adv_ef_(black_fog|white_fog0[1-3]|invisible_(big_)?dark_smoke)$/.test(name)) eff = name;
            }
          }
        }
        stage.setProfile?.(prof);
        await stage.setEffect(eff);
        if (stage.effect?.update) for (let k = 0; k < 6; k++) stage.effect.update(0.5);

        if (line.bg_picture) {
          await stage.setBackground(line.bg_picture);
          if (stage.fx?.update) for (let k = 0; k < 10; k++) stage.fx.update(0.3);
        }

        // Set character + motion (instant snap!)
        const chars = (line.character || '').split('\n').map(s => s.trim()).filter(Boolean);
        const motions = (line.motion || '').split('\n');
        const ids = chars.map(c => c.split(':')[0].trim().toLowerCase());
        const shown = line._src?.shown;
        const speaker = player.speakers?.[line.msg_character];
        let targetIds = [];
        if (shown) targetIds = ids;
        else if (ids.length) targetIds = ids;
        else if (speaker && line.msg_character && line.msg_character !== '???') targetIds = [speaker];

        // Instant card set (skips swapCharacter's 500ms blur tween -> 10x faster visual audit!)
        await stage.setCharacter(targetIds.length ? targetIds : null);
        targetIds.forEach((id, i) => {
          const m = motions[i]?.trim();
          if (m) stage.playMotion(m, i);
          if (m) stage.playOptions(m, i);
        });
        // Wait for async motion/option fetches to settle before advancing Cubism
        for (let w = 0; w < 25; w++) {
          if (!stage.cast.some(c => (c.model?.animator?.busy || 0) > 0)) break;
          await new Promise(r => setTimeout(r, 10));
        }
        if (stage.cardLayer) stage.cardLayer.alpha = 1;
        if (stage.bgLayer) stage.bgLayer.filters = [];
        // Advance Live2D slightly (~0.4 s) so expression/pose settles
        for (let k = 0; k < 4; k++) {
          for (const c of stage.cast) c.model?.update?.(100);
        }

        // Show exact textbox panel
        const still = (stage.bgName || '').startsWith('adv_still_');
        const monster = line._src?.panel === 'monster';
        const panel = !line.msg_character ? player.panels.system
          : monster ? (still && player.panels.monsterIllust ? player.panels.monsterIllust : player.panels.monster || player.panels.chara)
          : still && player.panels.illust ? player.panels.illust : player.panels.chara;
        for (const p of Object.values(player.panels)) if (p) p.show(p === panel);
        const ar = panel.find('anim_root');
        if (ar) { ar.view.alpha = 1; ar.view.y = ar.baseY ?? ar.view.y; }
        const nm = panel.find('txt_name');
        if (nm) nm.text.set(line.msg_character === '???' ? '？？？' : line.msg_character);
        const bd = panel.find('txt_tell');
        if (bd) bd.text.set(line.msg_text || '');
        const voiced = (line.voice || '').includes('advs_');
        panel.find('root_full_voice')?.show(voiced);
        panel.find('root_page_arrow')?.show(true);

        const src = line._src || {};
        if (!src.video || src.t == null) continue;
        const recImg = await fetchFrame(src.video, src.t);
        if (!recImg) continue;

        app.render();
        gV.clearRect(0, 0, CW, CH);
        gV.drawImage(app.view, 0, 0, app.view.width, app.view.height, 0, 0, CW, CH);
        const vPx = gV.getImageData(0, 0, CW, CH).data;

        // Find best framing zoom (FIT_ZOOMS) for scene alignment
        let bestZ = 1.0, bestScene = null;
        for (const z of FIT_ZOOMS) {
          gR.clearRect(0, 0, CW, CH);
          const [rx0, ry0, rx1, ry1] = zoomed([0, 0, 1, 1], 1 / z);
          const sw = recImg.naturalWidth, sh = recImg.naturalHeight;
          // Draw zoomed recording so its center matches viewer
          gR.drawImage(recImg, rx0 * sw, ry0 * sh, (rx1 - rx0) * sw, (ry1 - ry0) * sh, 0, 0, CW, CH);
          const rPx = gR.getImageData(0, 0, CW, CH).data;
          const sc = rgbCorr(vPx, rPx, [0.06, 0.34, 0.94, 0.86]);
          if (!bestScene || sc.r > bestScene.r) { bestScene = sc; bestZ = z; }
        }
        // Re-draw recording at bestZ for card/face/tint, and at 1.0 for UI bubble!
        gR.clearRect(0, 0, CW, CH);
        const sw = recImg.naturalWidth, sh = recImg.naturalHeight;
        const [rx0, ry0, rx1, ry1] = zoomed([0, 0, 1, 1], 1 / bestZ);
        gR.drawImage(recImg, rx0 * sw, ry0 * sh, (rx1 - rx0) * sw, (ry1 - ry0) * sh, 0, 0, CW, CH);
        const rScenePx = gR.getImageData(0, 0, CW, CH).data;

        const sideL = rgbCorr(vPx, rScenePx, [0.02, 0.34, 0.16, 0.82]);
        const sideR = rgbCorr(vPx, rScenePx, [0.84, 0.34, 0.98, 0.82]);
        const cardM = rgbCorr(vPx, rScenePx, [0.30, 0.32, 0.70, 0.84]);
        const faceM = rgbCorr(vPx, rScenePx, [0.38, 0.34, 0.62, 0.56]);

        // Unzoomed recording for UI speech bubble comparison
        gR.clearRect(0, 0, CW, CH);
        gR.drawImage(recImg, 0, 0, sw, sh, 0, 0, CW, CH);
        const rUiPx = gR.getImageData(0, 0, CW, CH).data;
        const bubM = rgbCorr(vPx, rUiPx, [0.18, 0.10, 0.82, 0.21]);

        const chromaDelta = Math.hypot((sideL.da + sideR.da) / 2, (sideL.db + sideR.db) / 2);
        const sideLumaDelta = Math.abs((sideL.dl + sideR.dl) / 2);

        out.push({
          sec: secFile,
          sid: line.scenario_id,
          video: src.video,
          t: src.t,
          spk: line.msg_character || '',
          ch: (line.character || '').replace(/\n/g, ','),
          bg: line.bg_picture || '',
          prof: prof || '',
          txt: (line.msg_text || '').replace(/\n/g, '/').slice(0, 30),
          scene_r: +bestScene.r.toFixed(3),
          scene_mae: +bestScene.mae.toFixed(1),
          chroma_d: +chromaDelta.toFixed(1),
          luma_d: +sideLumaDelta.toFixed(1),
          bub_mae: +bubM.mae.toFixed(1),
          bub_dl: +Math.abs(bubM.dl).toFixed(1),
          card_r: +cardM.r.toFixed(3),
          face_r: +faceM.r.toFixed(3),
          has_card: targetIds.length > 0,
          is_choice: (line.branch_list?.length || 0) > 1,
        });
      }
      return out;
    }, { secFile });
    allRows.push(...rows);
    console.log(`[w${workerId}] ${secFile}: ${rows.length} lines in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
  }
  await page.close();
  return allRows;
}

try {
  await waitServer();
  const browser = await chromium.launch({
    channel: 'chrome', headless: true,
    args: ['--autoplay-policy=no-user-gesture-required', '--use-angle=d3d11', '--enable-gpu', '--mute-audio'],
  });
  const tStart = Date.now();
  const shards = Array.from({ length: workers }, () => []);
  sections.forEach((s, i) => shards[i % workers].push(s));
  const parts = await Promise.all(shards.map((sh, k) => sh.length ? runWorker(browser, k, sh) : []));
  await browser.close();
  const rows = parts.flat();

  // Bucket flagged anomalies (exclude choice lines from bubble_bad to eliminate choice-blur noise)
  const sceneBad = rows.filter(r => r.scene_r < 0.50 && r.scene_mae > 34).sort((a, b) => a.scene_r - b.scene_r);
  const tintBad = rows.filter(r => r.chroma_d > 24 && r.scene_r >= 0.45).sort((a, b) => b.chroma_d - a.chroma_d);
  const bubbleBad = rows.filter(r => !r.is_choice && r.bub_mae > 48 && r.bub_dl > 35).sort((a, b) => b.bub_mae - a.bub_mae);
  const cardBad = rows.filter(r => r.has_card && r.scene_r >= 0.55 && r.face_r < 0.25 && r.card_r < 0.45).sort((a, b) => a.face_r - b.face_r);

  const report = {
    prefix,
    n_sections: sections.length,
    n_lines_scored: rows.length,
    elapsed_s: +((Date.now() - tStart) / 1000).toFixed(1),
    counts: {
      scene_bad: sceneBad.length,
      tint_bad: tintBad.length,
      bubble_bad: bubbleBad.length,
      card_bad: cardBad.length,
    },
    scene_bad: sceneBad.slice(0, 600),
    tint_bad: tintBad.slice(0, 600),
    bubble_bad: bubbleBad.slice(0, 300),
    card_bad: cardBad.slice(0, 400),
  };
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, JSON.stringify(report, null, 1), 'utf8');
  console.log(`Visual audit finished in ${report.elapsed_s}s (${rows.length} lines):`, JSON.stringify(report.counts));
} finally {
  server.close();
  for (const p of packCache.values()) if (p) try { fs.closeSync(p.fd); } catch {}
}
