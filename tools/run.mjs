// Headless runs of the viewer's comparison and detection, independent of the dev
// server and of any browser window (a covered or hidden window throttles timers;
// a dev-server reload restarts a run).
//
//   node viewer/tools/run.mjs compare 1028@3,1029@2,1010:83-110
//   node viewer/tools/run.mjs framing "n=40&videos=sb_"   (writes archive/detect/framing.json)
//   node viewer/tools/run.mjs detect "cards=keep&placement=keep&files=ch001_s1019.json&out=cards_x.json"
//
// It builds the viewer into viewer/dist-run (--no-build reuses it), serves the build
// with the viewer's own middleware (recordings, /__save into archive/detect), opens it
// in headless Chrome and waits for the page to set window.__done. Then:
//   compare - prints compare_summary.py for the saved reports
//   detect  - runs check_detect.py on the results; its failure fails the run
// Options: --port N (5182), --timeout MIN (240), --headed, --query "ref=sb&tag=sb" (compare options),
//   --workers N (F5): N pages in one browser, each on a share of the work. compare: the items are dealt out in turn;
//   detect: the sections are split by line count (needs placement=keep: a refit is one global fit), each page writes
//   <out>.shard<k>.json, merged into <out> before check_detect.py.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build, preview } from 'vite';
import { chromium } from 'playwright-core';

const VIEWER = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ROOT = path.resolve(VIEWER, '..');
const OUT_DIR = 'dist-run';

const args = process.argv.slice(2);
const flag = name => args.includes(name);
const opt = (name, d) => (args.includes(name) ? args[args.indexOf(name) + 1] : d);
const [mode, what] = args.filter((a, i) => !a.startsWith('--') && !args[i - 1]?.match(/^--(port|timeout|query|workers)$/));
if (!['compare', 'detect', 'framing'].includes(mode) || (mode === 'compare' && !what)) {
  console.error('usage: run.mjs compare <items> | run.mjs detect [query] | run.mjs framing [query]  [--no-build] [--port N] [--timeout MIN] [--headed]');
  process.exit(2);
}
const port = +opt('--port', 5182);
const timeoutMs = +opt('--timeout', 240) * 60_000;
const workers = Math.max(1, +opt('--workers', 1));
const config = { configFile: path.join(VIEWER, 'vite.config.js'), root: VIEWER, logLevel: 'warn' };

const python = script => (...a) => spawnSync('python', ['-I', path.join(ROOT, 'analysis', 'scripts', script), ...a],
  { cwd: ROOT, stdio: 'inherit', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }).status;

async function main() {
  // a placement refit saves into archive/detect but starts from the viewer's copy: keep them
  // in step, or a second refit drops the first one's families (2026-11-04: crusch, otto, ...)
  const fitted = path.join(ROOT, 'archive', 'detect', 'placement.json');
  // the framing table (framing.js) is read from public/data/
  const framing = path.join(ROOT, 'archive', 'detect', 'framing.json');
  if (fs.existsSync(framing)) fs.copyFileSync(framing, path.join(VIEWER, 'public', 'data', 'framing.json'));
  if (mode === 'detect' && fs.existsSync(fitted)) fs.copyFileSync(fitted, path.join(VIEWER, 'public', 'live2d', 'placement.json'));
  if (!flag('--no-build')) await build({ ...config, build: { outDir: OUT_DIR, emptyOutDir: true } });
  const server = await preview({ ...config, build: { outDir: OUT_DIR }, preview: { port, strictPort: true } });
  const browser = await chromium.launch({
    channel: 'chrome', headless: !flag('--headed'),
    args: ['--autoplay-policy=no-user-gesture-required', '--use-angle=d3d11', '--enable-gpu', '--mute-audio'],
  });
  let status = 1;
  try {
    const extra = opt('--query', '');       // e.g. --query "ref=sb&tag=sb": the viewer's compare options
    const out = (what || '').match(/(?:^|&)out=([^&]+)/)?.[1] || 'cards.json';
    const queries = shardQueries(extra, out);
    const start = Date.now();
    const status_ = queries.map(() => '');
    const dones = await Promise.all(queries.map(async (query, k) => {
      const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
      const tag = queries.length > 1 ? `[page ${k}] ` : '';
      page.on('console', m => { if (['warning', 'error'].includes(m.type())) console.log(`${tag}[page ${m.type()}] ${m.text()}`); });
      page.on('pageerror', e => console.log(`${tag}[page error] ${e.message}`));
      return drive(page, query, start, s => {
        status_[k] = s;
        process.stdout.write(`\r${status_.map(x => x.slice(0, Math.floor(100 / queries.length) - 1)).join(' | ').padEnd(100)}`);
      });
    }));
    process.stdout.write('\n');
    const failed = dones.find(d => d.error);
    if (failed) throw new Error(failed.error);
    const minutes = ((Date.now() - start) / 60_000).toFixed(1);
    if (mode === 'compare') {
      const saved = dones.flatMap(d => d.saved);
      console.log(`compared in ${minutes} min: ${saved.join(', ')}`);
      python('compare_summary.py')(path.join(ROOT, 'archive', 'detect'), ...saved.map(n => n.replace(/^compare_|\.json$/g, '')));
      status = 0;
    } else if (mode === 'framing') {
      console.log(`framing fitted in ${minutes} min: archive/detect/framing.json`);
      status = 0;
    } else if (/(?:^|&)motions=cache(?:&|$)/.test(what || '')) {
      console.log(`motion cache in ${minutes} min: archive/detect/${out}${queries.length > 1 ? ' (shards)' : ''}`);
      status = 0;
    } else if (/(?:^|&)(bgcheck|fidelity|matchdump)(?:=|&|$)/.test(what || '')) {
      console.log(`background / fidelity check in ${minutes} min: archive/detect/${out}`);
      status = 0;
    } else if (/(?:^|&)motions=traj(?:&|$)/.test(what || '') && /(?:^|&)(set=|calib=fit|variants=1|sheet=)/.test(what || '')) {
      console.log(`motions (set) in ${minutes} min: archive/detect/${out}${queries.length > 1 ? ' (shards)' : ''}`);
      status = 0;
    } else if (/(?:^|&)motions=traj(?:&|$)/.test(what || '')) {     // D6: its own sanity check
      if (queries.length > 1) mergeShards(out, queries.length);
      console.log(`motions in ${minutes} min: archive/detect/${out}`);
      status = python('motion_traj.py')('check', path.join(ROOT, 'archive', 'detect', out));
      if (status) console.log('sanity checks FAILED: do not apply these results');
    } else {
      if (queries.length > 1) mergeShards(out, queries.length);
      console.log(`detected in ${minutes} min: archive/detect/${out}`);
      // CHECK_DETECT_ARGS: more arguments for the check, from the chapter pipeline (--open N: chapters whose quake
      // verdicts are left for review; 2026-11-23, chapter 4's cards failed on chapter 3's open quakes)
      const extra = (process.env.CHECK_DETECT_ARGS || '').split(/\s+/).filter(Boolean);
      status = python('check_detect.py')(path.join(ROOT, 'archive', 'detect', out), ...extra);
      // 3: only a few single items failed (FLAG lines): the results stand, the items are for review (chapter_pipeline.py)
      if (status === 3) console.log('sanity checks passed with flagged items (FLAG lines): results kept');
      else if (status) console.log('sanity checks FAILED: do not apply these results');
    }
  } finally {
    await browser.close();
    await new Promise(r => server.httpServer.close(r));
  }
  process.exit(status);
}

// the page's query for each worker (F5)
function shardQueries(extra, out) {
  if (mode === 'compare') {
    const items = what.split(',');
    const n = Math.min(workers, items.length);
    return [...Array(n)].map((_, k) => `compare=${items.filter((_, i) => i % n === k).join(',')}${extra ? '&' + extra : ''}`);
  }
  if (workers === 1 || mode === 'framing') return [`${mode}&${what || ''}`];
  const q = new URLSearchParams(what || '');
  if (q.get('motions') === 'traj' && (q.get('set') || q.get('calib') === 'fit' || q.get('variants') === '1')) {   // D6 evaluation sets: sequences dealt out in turn, one file per page
    return [...Array(workers)].map((_, k) => {
      const sq = new URLSearchParams(q);
      sq.set('shard', `${k}/${workers}`);
      sq.set('out', out.replace(/\.json$/, `.shard${k}.json`));
      return `detect&${sq.toString()}`;
    });
  }
  if (q.get('matchdump')) return [...Array(workers)].map((_, k) => { const sq = new URLSearchParams(q); sq.set('shard', `${k}/${workers}`); return `detect&${sq.toString()}`; });
  if (q.get('motions') === 'cache') {         // D6 motion cache: the set's entries dealt out in turn, one binary per page
    return [...Array(workers)].map((_, k) => {
      const sq = new URLSearchParams(q);
      sq.set('shard', `${k}/${workers}`);
      sq.set('out', out.replace(/\.bin$/, `.shard${k}.bin`));
      return `detect&${sq.toString()}`;
    });
  }
  if (q.get('placement') !== 'keep' || q.get('redo')) throw new Error('detect --workers needs placement=keep (and no redo)');
  // the sections detect.js would run (index.json: rebuilt sections), split into shards of about equal line counts
  const index = JSON.parse(fs.readFileSync(path.join(VIEWER, 'public', 'data', 'index.json'), 'utf-8'));
  let files = index.flatMap(ch => ch.sections).filter(s => s.rebuilt).map(s => s.file);
  files = files.filter(f => !f.startsWith('cal_') || q.get('files')?.split(',').includes(f));   // as detect.js
  if (q.get('files')) files = files.filter(f => q.get('files').split(',').includes(f));
  const size = f => JSON.parse(fs.readFileSync(path.join(VIEWER, 'public', 'data', 'scenario', f), 'utf-8')).length;   // (the viewer's copy: calibration sections have no annotated file)
  const shards = [...Array(Math.min(workers, files.length))].map(() => ({ files: [], lines: 0 }));
  for (const f of files.map(f => [f, size(f)]).sort((a, b) => b[1] - a[1])) {
    const s = shards.reduce((a, b) => (b.lines < a.lines ? b : a));
    s.files.push(f[0]); s.lines += f[1];
  }
  return shards.map((s, k) => {
    const sq = new URLSearchParams(q);
    sq.set('files', s.files.join(','));
    sq.set('out', out.replace(/\.json$/, `.shard${k}.json`));
    return `detect&${sq.toString()}`;
  });
}

function mergeShards(out, n) {
  const dir = path.join(ROOT, 'archive', 'detect');
  const merged = {}, timing = [];
  for (let k = 0; k < n; k++) {
    const p = path.join(dir, out.replace(/\.json$/, `.shard${k}.json`));
    Object.assign(merged, JSON.parse(fs.readFileSync(p, 'utf-8')));
    fs.unlinkSync(p);
    const tp = p.replace(/\.json$/, '.timing.json');
    if (fs.existsSync(tp)) { timing.push(JSON.parse(fs.readFileSync(tp, 'utf-8'))); fs.unlinkSync(tp); }
  }
  fs.writeFileSync(path.join(dir, out), JSON.stringify(merged, null, 1));
  if (timing.length) fs.writeFileSync(path.join(dir, out.replace(/\.json$/, '.timing.json')), JSON.stringify(timing, null, 1));
}

// one page's run: wait for window.__done, reporting its status line and stalls
async function drive(page, query, start, report) {
  await page.goto(`http://localhost:${port}/?${query}`);
  let last = '', lastChange = Date.now(), stalled = false;
  for (;;) {
    if (Date.now() - start > timeoutMs) throw new Error('timed out');
    await page.waitForTimeout(2000);
    const done = await page.evaluate(() => window.__done || null);
    if (done) return done;
    const s = await page.evaluate(() => document.querySelector('#status')?.textContent || '');
    if (s && s !== last) { last = s; lastChange = Date.now(); stalled = false; report(s); }
    // a status line that stays put for 2 minutes: say where the page is stuck (once per stall)
    if (!stalled && Date.now() - lastChange > 120_000) {
      stalled = true;
      const d = await page.evaluate(() => {
        const v = document.querySelector('#ref-video'), p = window.viewer?.player;
        return { status: document.querySelector('#status')?.textContent, token: p?.token, auto: p?.auto, scale: p?.timeScale,
          video: v && { src: v.src, readyState: v.readyState, networkState: v.networkState, seeking: v.seeking, t: v.currentTime, error: v.error?.message },
          glLost: window.viewer?.app?.renderer?.gl?.isContextLost?.() };
      }).catch(e => String(e));
      console.log(`\n[stalled 2 min] ${query}: ${JSON.stringify(d)}`);
    }
  }
}

main().catch(e => { console.error(e); process.exit(1); });
