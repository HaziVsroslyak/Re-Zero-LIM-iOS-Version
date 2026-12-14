// Zero-dependency Node.js static server for macOS/Linux (or Windows with Node).
// Usage: node serve.mjs [port] [host]   (default: 0.0.0.0:5180, accessible on LAN/Wi-Fi)
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const LOCAL_DIR = path.resolve(ROOT, '..', '..', '..');

function detectAddOnDirs() {
  let ver = null;
  try {
    const info = JSON.parse(fs.readFileSync(path.join(LOCAL_DIR, 'installed.json'), 'utf8'));
    if (info?.addOnVersion) ver = String(info.addOnVersion);
  } catch {}
  if (!ver) {
    try {
      const dirs = fs.readdirSync(path.join(LOCAL_DIR, 'AddOn'), { withFileTypes: true })
        .filter(e => e.isDirectory()).map(e => e.name).sort();
      ver = dirs.at(-1) || null;
    } catch {}
  }
  if (!ver) return { ver: null, dirs: [] };
  const addOnRoot = path.join(LOCAL_DIR, 'AddOn', ver);
  const dirs = [path.join(addOnRoot, 'viewer', 'dist'), path.join(addOnRoot, 'Update')]
    .filter(d => { try { return fs.statSync(d).isDirectory(); } catch { return false; } });
  return { ver: dirs.length ? ver : null, dirs };
}

const ADDON = detectAddOnDirs();
const DIRS = [...ADDON.dirs, path.join(ROOT, 'dist'), path.join(ROOT, 'public')];
const PORT = +(process.argv[2] || process.env.PORT || 5180);
const HOST = process.argv[3] || process.env.HOST || '0.0.0.0';
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.png': 'image/png', '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
  '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4',
  '.aac': 'audio/aac', '.wav': 'audio/wav', '.webm': 'video/webm',
  '.mp4': 'video/mp4', '.fnt': 'text/xml; charset=utf-8', '.xml': 'text/xml; charset=utf-8',
  '.wasm': 'application/wasm', '.moc3': 'application/octet-stream',
  '.ttf': 'font/ttf', '.otf': 'font/otf', '.woff': 'font/woff', '.woff2': 'font/woff2',
};

function resolveFile(url) {
  let rel;
  try { rel = decodeURIComponent((url || '/').split('?')[0]); } catch { return null; }
  if (rel === '/' || rel === '') rel = '/index.html';
  rel = rel.replace(/^\/+/, '');
  if (rel === 'ios-compat.js') {
    const shim = path.join(ROOT, 'tools', 'ios-compat.js');
    try { if (fs.statSync(shim).isFile()) return shim; } catch {}
  }
  for (const base of DIRS) {
    const full = path.resolve(base, rel);
    if (!full.startsWith(base + path.sep) && full !== base) continue;
    try { if (fs.statSync(full).isFile()) return full; } catch {}
  }
  return null;
}

http.createServer((req, res) => {
  if (req.method !== 'GET' && req.method !== 'HEAD') { res.writeHead(405); return res.end(); }
  const file = resolveFile(req.url);
  if (!file) { res.writeHead(404); return res.end(); }
  const ext = path.extname(file).toLowerCase();
  const type = MIME[ext] || 'application/octet-stream';
  const baseName = path.basename(file).toLowerCase();

  // Inject iOS viewport/PWA meta + runtime shim into index.html without modifying Add-On files on disk.
  if (baseName === 'index.html') {
    let html = fs.readFileSync(file, 'utf8');
    html = html.replace(
      /<meta\s+name="viewport"[^>]*>/i,
      '<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">'
    );
    const inject = [
      '<meta name="apple-mobile-web-app-capable" content="yes">',
      '<meta name="mobile-web-app-capable" content="yes">',
      '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
      '<meta name="apple-mobile-web-app-title" content="Re:Zero LIM">',
      '<link rel="manifest" href="/manifest.json">',
      '<script src="/ios-compat.js?v=4"></script>',
    ].join('\n  ');
    if (!html.includes('/ios-compat.js')) {
      html = html.replace('</head>', `  ${inject}\n</head>`);
    }
    // Cache-bust main bundle so Safari loads the in-memory touch & font-scale patches immediately
    html = html.replace(/(src="\/assets\/index-[^"]+\.js)(")/i, '$1?iospatch=4$2');
    const buf = Buffer.from(html, 'utf8');
    res.writeHead(200, { 'Content-Type': type, 'Content-Length': buf.length, 'Cache-Control': 'no-cache' });
    return res.end(req.method === 'HEAD' ? undefined : buf);
  }

  // In-memory patches for the main bundle (keeps Add-On files on disk untouched):
  // 1) PIXI v6 touch button mapping: 1 finger -> button 0 (play/advance), 2 fingers -> button 1 (toggle hide UI)
  // 2) Increase button drag-cancel threshold (>12 -> >45) for reliable mobile taps
  // 3) Dialogue font scale (__rezelosFontScale) + auto-shrink to prevent text overflowing frames
  if (ext === '.js' && baseName.startsWith('index-')) {
    let js = fs.readFileSync(file, 'utf8');
    js = js.replace(
      'typeof a.button>"u"&&(a.button=e.touches.length?1:0)',
      'a.button=(function(){if(e.type==="touchstart"){var tg=!globalThis.__rezelosMT&&e.touches.length>=2;if(e.touches.length>=2)globalThis.__rezelosMT=!0;return tg&&n===0?1:0}if(e.type==="touchend"||e.type==="touchcancel"){var b=globalThis.__rezelosMT?1:0;if(e.touches.length===0)globalThis.__rezelosMT=!1;return b}return 0})()'
    );
    js = js.replace(
      'Math.hypot(h.data.global.x-a.x,h.data.global.y-a.y)>12&&(a=null,l())',
      'Math.hypot(h.data.global.x-a.x,h.data.global.y-a.y)>45&&(a=null,l())'
    );
    js = js.replace(
      'layout(t){const e=this.c.m_enableAutoSizing;let i=(e?this.c.m_fontSizeMax:this.c.m_fontSize)||this.c.m_fontSizeBase||36;const n=e?this.c.m_fontSizeMin:i,',
      'layout(t){if(globalThis.__rezelosTexts)globalThis.__rezelosTexts.add(this);const e=this.c.m_enableAutoSizing,sc=globalThis.__rezelosFontScale||1;let i=((e?this.c.m_fontSizeMax:this.c.m_fontSize)||this.c.m_fontSizeBase||36)*sc;const n=Math.min(e?this.c.m_fontSizeMin*sc:i,this.h>0&&this.w>0?Math.max(14,i*0.65):i),'
    );
    js = js.replace(
      'playMovie(t,e,i){this.stopMovie();const n=document.createElement("video");n.src=`/movie/${t}.webm`,n.playsInline=!0;const s=new jt().beginFill(0).drawRect(-180,0,1440,Ft).endFill(),a=this.clipFrame(ut.from(n),e);return this.movieSprite=a[0],this.movieLayer.addChild(s,...a),n.onended=()=>{this.stopMovie(),i==null||i()},n.play().catch(()=>i==null?void 0:i()),this.movie=n,n}',
      'playMovie(t,e,i){this.stopMovie();const n=document.createElement("video"),ext=globalThis.__REZELOS_MEDIA_MODE==="compat"?".mp4":".webm";n.src=`/movie/${t}${ext}`,n.playsInline=!0,n.setAttribute("playsinline",""),n.setAttribute("webkit-playsinline",""),n.style.cssText="position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000;pointer-events:none;z-index:5;";const wrap=document.getElementById("stage")||document.body;wrap.appendChild(n);let done=!1;const fin=()=>{if(done)return;done=!0,this.stopMovie(),i==null||i()};return n.onended=fin,n.onerror=fin,n.play().catch(fin),this.movie=n,n}'
    );
    js = js.replace(
      'stopMovie(){this.movie&&(Ce(this.movie),this.movie=null),this.movieLayer.removeChildren()}',
      'stopMovie(){this.movie&&(this.movie.remove&&this.movie.remove(),Ce(this.movie),this.movie=null),this.movieLayer.removeChildren()}'
    );
    const buf = Buffer.from(js, 'utf8');
    res.writeHead(200, { 'Content-Type': type, 'Content-Length': buf.length, 'Cache-Control': 'no-cache' });
    return res.end(req.method === 'HEAD' ? undefined : buf);
  }

  const size = fs.statSync(file).size;
  const cacheControl = (ext === '.html' || baseName === 'sw.js' || baseName === 'ios-compat.js') ? 'no-cache' : 'public, max-age=86400';
  const m = /bytes=(\d*)-(\d*)/.exec(req.headers.range || '');
  let start = 0, end = size - 1, code = 200;
  const headers = { 'Content-Type': type, 'Accept-Ranges': 'bytes', 'Cache-Control': cacheControl };
  if (m) {
    if (m[1]) { start = +m[1]; end = m[2] ? Math.min(+m[2], size - 1) : size - 1; }
    else if (m[2]) { start = Math.max(0, size - +m[2]); }
    if (start >= size || start > end) {
      res.writeHead(416, { 'Content-Range': `bytes */${size}` });
      return res.end();
    }
    code = 206;
    headers['Content-Range'] = `bytes ${start}-${end}/${size}`;
  }
  headers['Content-Length'] = size === 0 ? 0 : end - start + 1;
  res.writeHead(code, headers);
  if (req.method === 'HEAD' || headers['Content-Length'] === 0) return res.end();
  const s = fs.createReadStream(file, { start, end });
  res.on('close', () => s.destroy());
  s.pipe(res);
}).listen(PORT, HOST, () => {
  console.log(`Re:Zero Lost in Memories${ADDON.ver ? ` — ReCollectioN Add-On ${ADDON.ver}` : ''} running at:`);
  console.log(`  Local:   http://127.0.0.1:${PORT}/`);
  if (HOST === '0.0.0.0' || HOST === '::') {
    for (const ifaces of Object.values(os.networkInterfaces())) {
      for (const info of ifaces || []) {
        if (info.family === 'IPv4' && !info.internal) {
          console.log(`  Network: http://${info.address}:${PORT}/`);
        }
      }
    }
  } else if (HOST !== '127.0.0.1') {
    console.log(`  Host:    http://${HOST}:${PORT}/`);
  }
});
