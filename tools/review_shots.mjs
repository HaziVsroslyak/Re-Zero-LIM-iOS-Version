// Viewer screenshots of chosen lines, for the override review (analysis/scripts/review_lines.py, docs/notes/override-review.md).
//
//   node viewer/tools/review_shots.mjs <job.json>
//
// job.json: { "sid": 1019, "file": "ch001_s1019.json", "out": "<dir>",
//             "pages": [ { "name": "orig", "ids": [11, 25], "patch": {} },
//                        { "name": "fix1", "ids": [25], "patch": { "25": { "character": "emilia02", ... } } } ] }
//
// Each page plays every id on its own (the viewer's compare mode, ×5, auto) with the section's lines patched as the
// override would set them (apply_detections.apply_line_overrides), and saves the viewer's panel 1 s of game time into
// the line and once its text is typed in full: <out>/<page>_<id>_early.png, <out>/<page>_<id>_full.png.
// Nothing is written into archive/detect (the compare report is dropped). Its own build (viewer/dist-review, rebuilt
// when viewer/src is newer) and port (5187), so it runs beside run.mjs.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build, preview } from 'vite';
import { chromium } from 'playwright-core';

const VIEWER = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const OUT_DIR = 'dist-review';
let PORT = Number(process.env.REVIEW_PORT || 5187);   // review_lines.render picks a free one; taken in between: the next
const config = { configFile: path.join(VIEWER, 'vite.config.js'), root: VIEWER, logLevel: 'error' };

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf-8'));
fs.mkdirSync(job.out, { recursive: true });

function newest(dir) {
  let t = 0;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    t = Math.max(t, e.isDirectory() ? newest(p) : fs.statSync(p).mtimeMs);
  }
  return t;
}

// the override as apply_detections applies it, plus what the viewer needs to play a set motion
function motionFor(model, motion) {
  const m = /^AC_.+?_((?:act|face)_.*)$/i.exec(motion.trim());
  if (!m) return motion;
  const name = `AC_${model}_${m[1]}`;
  return fs.existsSync(path.join(VIEWER, 'public', 'live2d', model, 'motions', name + '.motion3.json')) ? name : '';
}
function patched(lines, patch) {
  for (const x of lines) {
    const set = patch[String(x.scenario_id)];
    if (!set) continue;
    const src = x._src ||= {};
    const old = { ...x };
    Object.assign(x, set);
    if ('character' in set) src.shown = 'override';
    if ('character' in set && set.character !== old.character && !('motion' in set) && x.motion) {
      const cast = x.character.split('\n'), motions = x.motion.split('\n');
      x.motion = cast.map((c, i) => (c.trim() && (motions[i] || '').trim() ? motionFor(c.trim(), motions[i]) : motions[i] || '')).join('\n');
    }
    // the viewer plays a published act only where detection read one (card_motion); a reviewed motion is one
    if ('motion' in set) {
      const m = (set.motion || '').split('\n')[0].trim();
      if (m) src.card_motion = 'ac_' + m.slice(3); else { delete src.card_motion; src.card_idle = true; }
    }
  }
  return lines;
}

// collects the panel at 1 s of game time into each line and once its text is typed in full (as compare.js times them)
const CAPTURE = times => {
  window.__shots = {};
  const hook = () => {
    const p = window.viewer?.player;
    if (!p) return setTimeout(hook, 50);
    p.addEventListener('textStart', e => {
      const line = e.detail.line, id = line.scenario_id;
      const shot = key => {
        const c = document.createElement('canvas');
        c.width = 814; c.height = 1080;
        c.getContext('2d').drawImage(window.viewer.app.view, 0, 0, 814, 1080);
        (window.__shots[id] ||= {})[key] = c.toDataURL('image/png');
      };
      const chars = (line.msg_text || '').replace(/\n/g, '').length;
      setTimeout(() => shot('early'), 1000 / p.timeScale);
      setTimeout(() => shot('full'), (chars / 10 + 0.6) * 1000 / p.timeScale);
      // job.times: extra moments, in seconds of game time from the text's start (t<seconds>)
      for (const g of times || []) setTimeout(() => shot(`t${g}`), g * 1000 / p.timeScale);
    });
  };
  hook();
};

async function main() {
  const dist = path.join(VIEWER, OUT_DIR, 'index.html');
  if (!fs.existsSync(dist) || fs.statSync(dist).mtimeMs < newest(path.join(VIEWER, 'src'))) {
    console.log('building the viewer (viewer/dist-review) ...');
    await build({ ...config, build: { outDir: OUT_DIR, emptyOutDir: true } });
  }
  // two reviewers starting at once can both find a port free (2026-11-23, 3031:82 got a "missing" fix column)
  let server;
  for (let k = 0; ; k++) {
    try {
      server = await preview({ ...config, build: { outDir: OUT_DIR }, preview: { port: PORT, strictPort: true } });
      break;
    } catch (e) {
      if (k >= 12 || !/in use|EADDRINUSE/i.test(String(e && e.message))) throw e;
      PORT += 1;
    }
  }
  const browser = await chromium.launch({
    channel: 'chrome', headless: true,
    args: ['--autoplay-policy=no-user-gesture-required', '--use-angle=d3d11', '--enable-gpu', '--mute-audio'],
  });
  const original = fs.readFileSync(path.join(VIEWER, 'public', 'data', 'scenario', job.file), 'utf-8');
  let failed = 0;
  try {
    for (const pg of job.pages) {
      if (!pg.ids.length) continue;
      const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
      page.on('pageerror', e => console.log(`[page error] ${e.message}`));
      await page.addInitScript(CAPTURE, job.times || null);
      await page.route(`**/data/scenario/${job.file}`, r => r.fulfill({ contentType: 'application/json',
        body: JSON.stringify(patched(JSON.parse(original), pg.patch || {})) }));
      // the compare report: kept per line (its rows' correlations with the recording: scene, card, face, bubble)
      await page.route('**/__save**', r => {
        try {
          const rep = JSON.parse(r.request().postData() || '{}');
          for (const row of rep.rows || []) fs.writeFileSync(path.join(job.out, `${pg.name}_${row.id}_report.json`), JSON.stringify(row.checks));
        } catch {}
        return r.fulfill({ body: 'ok' });
      });
      // pg.run: the lines played on in one item (what a line leaves on carries to the next), else each line alone
      const items = pg.run ? `${job.sid}:${Math.min(...pg.ids)}-${Math.max(...pg.ids)}`
        : pg.ids.map(id => `${job.sid}:${id}-${id}`).join(',');
      // job.query: extra compare options (e.g. play=1&mscale=1: straightbet played at x1, docs/findings.md speed mode)
      await page.goto(`http://localhost:${PORT}/?compare=${items}${job.query ? '&' + job.query : ''}`);
      const t0 = Date.now();
      let done = null;
      while (!(done = await page.evaluate(() => window.__done || null))) {
        if (Date.now() - t0 > 30 * 60_000) { done = { error: 'timed out' }; break; }
        await page.waitForTimeout(500);
      }
      if (done.error) console.log(`[${pg.name}] ${done.error}`);
      const shots = await page.evaluate(() => window.__shots);
      for (const id of pg.ids) {
        for (const key of ['early', 'full', ...(job.times || []).map(g => `t${g}`)]) {
          const url = shots[id]?.[key];
          if (!url) { console.log(`[${pg.name}] line ${id}: no ${key} shot`); failed++; continue; }
          fs.writeFileSync(path.join(job.out, `${pg.name}_${id}_${key}.png`), Buffer.from(url.split(',')[1], 'base64'));
        }
      }
      await page.close();
    }
    if (job.atlas) failed += await atlas(browser, job);
  } finally {
    await browser.close();
    await new Promise(r => server.httpServer.close(r));
  }
  process.exit(failed ? 1 : 0);
}

// job.atlas: { line: <id to start the viewer on>, items: [{ name, model, motion? }] } -> <out>/<name>.png, the panel with
// that model alone on a black background, 1 s after the motion starts, and <name>__held.png 4 s after (the act has
// crossfaded into the pose it holds by then: exit at 0.9 of the act, AnimatorController); no motion: the idle pose
async function atlas(browser, job) {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.on('pageerror', e => console.log(`[page error] ${e.message}`));
  await page.route('**/__save**', r => r.fulfill({ body: 'ok' }));
  await page.goto(`http://localhost:${PORT}/?compare=${job.sid}:${job.atlas.line}-${job.atlas.line}`);
  while (!(await page.evaluate(() => window.__done || null))) await page.waitForTimeout(300);
  let failed = 0;
  for (const it of job.atlas.items) {
    const url = await page.evaluate(async ({ model, motion }) => {
      const st = window.viewer.stage, wait = ms => new Promise(r => setTimeout(r, ms));
      if (st.castKey !== model || !window.__atlasInit) {
        window.__atlasInit = true;
        await st.setBackground('adv_bg001_black');
        await st.swapCharacter([model]);
        await wait(600);
      }
      const shot = () => {
        const c = document.createElement('canvas');
        c.width = 814; c.height = 1080;
        c.getContext('2d').drawImage(window.viewer.app.view, 0, 0, 814, 1080);
        return c.toDataURL('image/png');
      };
      if (motion) st.playMotion(motion);
      await wait(1000);
      const early = shot();
      await wait(3000);
      return [early, shot()];
    }, it).catch(e => { console.log(`[atlas] ${it.name}: ${e.message}`); return null; });
    if (!url) { failed++; continue; }
    // the act 1 s in, and 4 s in: by then it has settled into the pose it holds (what a line's end shows)
    fs.writeFileSync(path.join(job.out, `${it.name}.png`), Buffer.from(url[0].split(',')[1], 'base64'));
    fs.writeFileSync(path.join(job.out, `${it.name}__held.png`), Buffer.from(url[1].split(',')[1], 'base64'));
  }
  await page.close();
  return failed;
}

main().catch(e => { console.error(e); process.exit(1); });
