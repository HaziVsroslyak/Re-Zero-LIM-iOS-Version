// What the browser shows when a recording is seeked to t (F4 check): for each "video|t" in a list, seek the way
// detect.js does (wait for the presented frame), and save the game panel as archive/snaps/fc_<k>.png. Then
// analysis/scripts/frame_check.py compares them with ffmpeg's frames around t and with the frame store.
//
//   node viewer/tools/frame_check.mjs <list.txt>   (one "video|t" per line; serves viewer/dist-run on port 5183)
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { preview } from 'vite';
import { chromium } from 'playwright-core';

const VIEWER = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const items = fs.readFileSync(process.argv[2], 'utf-8').split(/\r?\n/).filter(Boolean).map(l => l.split('|'));
const server = await preview({ configFile: path.join(VIEWER, 'vite.config.js'), root: VIEWER, logLevel: 'warn',
  build: { outDir: 'dist-run' }, preview: { port: 5183, strictPort: true } });
const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--use-angle=d3d11', '--enable-gpu', '--mute-audio'] });
try {
  const page = await browser.newPage();
  await page.goto('http://localhost:5183/frames-check-blank');
  const n = await page.evaluate(async items => {
    const v = document.createElement('video');
    v.muted = true;
    const c = document.createElement('canvas');
    c.width = 814; c.height = 1080;
    const g = c.getContext('2d');
    let name = null, k = 0;
    for (const [video, t] of items) {
      if (name !== video) {
        name = video;
        v.src = `/recordings/${video}.mp4`;
        await new Promise(r => { v.onloadeddata = r; });
      }
      const presented = new Promise(r => { v.requestVideoFrameCallback(r); setTimeout(r, 300); });
      v.currentTime = +t;
      await new Promise(r => { v.onseeked = r; });
      await presented;
      g.drawImage(v, 552, 0, 814, 1080, 0, 0, 814, 1080);
      const png = await new Promise(r => c.toBlob(r, 'image/png'));
      await fetch(`/__snap?name=fc_${k++}`, { method: 'POST', body: png });
    }
    return k;
  }, items);
  console.log(`saved ${n} frames to archive/snaps/fc_*.png`);
} finally {
  await browser.close();
  await new Promise(r => server.httpServer.close(r));
}
