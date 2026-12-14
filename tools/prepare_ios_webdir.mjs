#!/usr/bin/env node
// Prepares Capacitor iOS webDir (dist-ios) for any of the 6 requested build variants:
//   --langs=ru-en | en-ja | ru-ja
//   --media=native184 | compat
//   [--with-assets]   (also copies public/ assets into dist-ios for standalone IPA bundling)
//
// Usage:
//   node tools/prepare_ios_webdir.mjs --langs=ru-en --media=native184
//   node tools/prepare_ios_webdir.mjs --langs=ru-ja --media=compat --with-assets
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const LOCAL_DIR = path.resolve(ROOT, '..', '..', '..');
const OUT = path.join(ROOT, 'dist-ios');

const args = process.argv.slice(2);
const langsArg = (args.find(a => a.startsWith('--langs='))?.split('=')[1] || 'ru-en').toLowerCase();
const mediaArg = (args.find(a => a.startsWith('--media='))?.split('=')[1] || 'native184').toLowerCase();
const addonArg = args.find(a => a.startsWith('--addon='))?.split('=')[1] || null;
const withAssets = args.includes('--with-assets');

const LANG_MAP = {
  'ru-en': ['ru', 'en'],
  'en-ja': ['en', 'ja'],
  'ru-ja': ['ru', 'ja'],
};
if (!LANG_MAP[langsArg]) {
  console.error(`Invalid --langs=${langsArg}. Expected: ru-en, en-ja, or ru-ja`);
  process.exit(1);
}
if (!['native184', 'compat'].includes(mediaArg)) {
  console.error(`Invalid --media=${mediaArg}. Expected: native184 or compat`);
  process.exit(1);
}
const LANGS = LANG_MAP[langsArg];
const DEFAULT_LANG = LANGS[0];

function detectAddOnRoot() {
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
  return ver ? path.join(LOCAL_DIR, 'AddOn', ver) : null;
}

function copyDir(src, dst, filter = null) {
  if (!fs.existsSync(src)) return;
  fs.mkdirSync(dst, { recursive: true });
  for (const e of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, e.name);
    const d = path.join(dst, e.name);
    if (filter && !filter(s, e)) continue;
    if (e.isDirectory()) copyDir(s, d, filter);
    else fs.copyFileSync(s, d);
  }
}

const addOnRoot = addonArg ? path.resolve(addonArg) : detectAddOnRoot();
const srcDist = (addOnRoot && fs.existsSync(path.join(addOnRoot, 'viewer', 'dist', 'index.html')))
  ? path.join(addOnRoot, 'viewer', 'dist')
  : path.join(ROOT, 'dist');

console.log(`Preparing iOS webDir: ${OUT}`);
console.log(`  Source dist: ${srcDist}`);
console.log(`  Languages:   ${LANGS.join(', ')} (default: ${DEFAULT_LANG})`);
console.log(`  Media mode:  ${mediaArg}`);
console.log(`  Copy public: ${withAssets}`);

fs.rmSync(OUT, { recursive: true, force: true });
copyDir(srcDist, OUT);

// Copy iOS runtime shim from tools/ (tracked in Git so CI always includes it!) & optional PWA files
const shimSrc = path.join(ROOT, 'tools', 'ios-compat.js');
if (fs.existsSync(shimSrc)) fs.copyFileSync(shimSrc, path.join(OUT, 'ios-compat.js'));
for (const f of ['manifest.json', 'sw.js', 'apple-touch-icon.png']) {
  const s = path.join(ROOT, 'public', f);
  if (fs.existsSync(s)) fs.copyFileSync(s, path.join(OUT, f));
}

// Copy Add-On Update/ (fonts + ONLY the requested i18n language folders)
if (addOnRoot && fs.existsSync(path.join(addOnRoot, 'Update'))) {
  const upd = path.join(addOnRoot, 'Update');
  copyDir(path.join(upd, 'fonts'), path.join(OUT, 'fonts'));
  const i18nSrc = path.join(upd, 'i18n');
  const i18nDst = path.join(OUT, 'i18n');
  if (fs.existsSync(i18nSrc)) {
    fs.mkdirSync(i18nDst, { recursive: true });
    for (const e of fs.readdirSync(i18nSrc, { withFileTypes: true })) {
      if (e.isDirectory()) {
        if (LANGS.includes(e.name)) copyDir(path.join(i18nSrc, e.name), path.join(i18nDst, e.name));
      } else {
        fs.copyFileSync(path.join(i18nSrc, e.name), path.join(i18nDst, e.name));
      }
    }
  }
}

// Optionally copy public/ assets (for standalone offline IPA bundling)
if (withAssets) {
  copyDir(path.join(ROOT, 'public'), OUT, (fullPath, entry) => {
    if (entry.isDirectory()) return true;
    const ext = path.extname(fullPath).toLowerCase();
    // In compat mode, skip .ogg/.webm if converted .m4a/.mp4 exist; in native184, skip .m4a/.mp4 duplicates
    if (mediaArg === 'compat' && ext === '.ogg' && fs.existsSync(fullPath.slice(0, -4) + '.m4a')) return false;
    if (mediaArg === 'compat' && ext === '.webm' && fs.existsSync(fullPath.slice(0, -5) + '.mp4')) return false;
    if (mediaArg === 'native184' && (ext === '.m4a' || ext === '.mp4')) return false;
    return true;
  });
}

// Patch index.html for iOS WKWebView + Capacitor + selected default language + media mode
const indexPath = path.join(OUT, 'index.html');
let html = fs.readFileSync(indexPath, 'utf8');
html = html.replace(
  /<meta\s+name="viewport"[^>]*>/i,
  '<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">'
);
html = html.replace(/['"]ja['"]\s*,\s*['"]en['"]\s*,\s*['"]ru['"]/g, LANGS.map(l => `'${l}'`).join(', '));
html = html.replace(/:\s*['"]en['"];/, `: '${DEFAULT_LANG}';`);
const headInject = [
  '<meta name="apple-mobile-web-app-capable" content="yes">',
  '<meta name="mobile-web-app-capable" content="yes">',
  '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
  `<script>globalThis.__REZELOS_MEDIA_MODE = ${JSON.stringify(mediaArg)}; globalThis.__REZELOS_LANGS = ${JSON.stringify(LANGS)};</script>`,
  '<script src="./ios-compat.js"></script>',
].join('\n  ');
if (!html.includes('ios-compat.js')) {
  html = html.replace('</head>', `  ${headInject}\n</head>`);
}
// Use relative ./assets/ paths for Capacitor WKWebView compatibility
html = html.replace(/(src|href)="\/assets\//g, '$1="./assets/');
html = html.replace(/src="\/lib\//g, 'src="./lib/');
fs.writeFileSync(indexPath, html, 'utf8');

// Patch main JS bundle inside dist-ios/assets/
const assetsDir = path.join(OUT, 'assets');
if (fs.existsSync(assetsDir)) {
  for (const name of fs.readdirSync(assetsDir)) {
    if (!name.startsWith('index-') || !name.endsWith('.js')) continue;
    const p = path.join(assetsDir, name);
    let js = fs.readFileSync(p, 'utf8');
    // 1) Restrict language switcher to selected 2-language variant
    js = js.replace('const Ke=["ja","en","ru"]', `const Ke=${JSON.stringify(LANGS)}`);
    // 2) PIXI v6 touch button mapping: 1 finger = play (0), 2 fingers = hide UI (1)
    js = js.replace(
      'typeof a.button>"u"&&(a.button=e.touches.length?1:0)',
      'a.button=(function(){if(e.type==="touchstart"){var tg=!globalThis.__rezelosMT&&e.touches.length>=2;if(e.touches.length>=2)globalThis.__rezelosMT=!0;return tg&&n===0?1:0}if(e.type==="touchend"||e.type==="touchcancel"){var b=globalThis.__rezelosMT?1:0;if(e.touches.length===0)globalThis.__rezelosMT=!1;return b}return 0})()'
    );
    // 3) Increase button tap wobble tolerance (12 stage px is only ~4 CSS px on iPhone, causing "Далее" taps to cancel)
    js = js.replace(
      'Math.hypot(h.data.global.x-a.x,h.data.global.y-a.y)>12&&(a=null,l())',
      'Math.hypot(h.data.global.x-a.x,h.data.global.y-a.y)>45&&(a=null,l())'
    );
    // 4) Font scale & auto-shrink inside text boxes
    js = js.replace(
      'layout(t){const e=this.c.m_enableAutoSizing;let i=(e?this.c.m_fontSizeMax:this.c.m_fontSize)||this.c.m_fontSizeBase||36;const n=e?this.c.m_fontSizeMin:i,',
      'layout(t){if(globalThis.__rezelosTexts)globalThis.__rezelosTexts.add(this);const e=this.c.m_enableAutoSizing,sc=globalThis.__rezelosFontScale||1;let i=((e?this.c.m_fontSizeMax:this.c.m_fontSize)||this.c.m_fontSizeBase||36)*sc;const n=Math.min(e?this.c.m_fontSizeMin*sc:i,this.h>0&&this.w>0?Math.max(14,i*0.65):i),'
    );
    // 5) Fix playMovie/stopMovie on iOS WebKit: render <video> directly in DOM overlay (WebGL texImage2D fails on WebM/VP9)
    //    and ALWAYS call this.stopMovie() on error/catch so the black overlay never gets stuck over the game.
    const oldPlayMovie = 'playMovie(t,e,i){this.stopMovie();const n=document.createElement("video");n.src=`/movie/${t}.webm`,n.playsInline=!0;const s=new jt().beginFill(0).drawRect(-180,0,1440,Ft).endFill(),a=this.clipFrame(ut.from(n),e);return this.movieSprite=a[0],this.movieLayer.addChild(s,...a),n.onended=()=>{this.stopMovie(),i==null||i()},n.play().catch(()=>i==null?void 0:i()),this.movie=n,n}';
    const newPlayMovie = 'playMovie(t,e,i){this.stopMovie();const n=document.createElement("video"),ext=globalThis.__REZELOS_MEDIA_MODE==="compat"?".mp4":".webm";n.src=`/movie/${t}${ext}`,n.playsInline=!0,n.setAttribute("playsinline",""),n.setAttribute("webkit-playsinline",""),n.style.cssText="position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000;pointer-events:none;z-index:5;";const wrap=document.getElementById("stage")||document.body;wrap.appendChild(n);let done=!1;const fin=()=>{if(done)return;done=!0,this.stopMovie(),i==null||i()};return n.onended=fin,n.onerror=fin,n.play().catch(fin),this.movie=n,n}';
    js = js.replace(oldPlayMovie, newPlayMovie);
    js = js.replace(
      'stopMovie(){this.movie&&(Ce(this.movie),this.movie=null),this.movieLayer.removeChildren()}',
      'stopMovie(){this.movie&&(this.movie.remove&&this.movie.remove(),Ce(this.movie),this.movie=null),this.movieLayer.removeChildren()}'
    );
    // 6) Compat media mode: rewrite remaining .ogg -> .m4a and .webm -> .mp4
    if (mediaArg === 'compat') {
      js = js.replace(/\.ogg`/g, '.m4a`').replace(/\.ogg"/g, '.m4a"').replace(/\.ogg'/g, ".m4a'");
      js = js.replace(/\.webm`/g, '.mp4`').replace(/\.webm"/g, '.mp4"').replace(/\.webm'/g, ".mp4'");
    }
    fs.writeFileSync(p, js, 'utf8');
  }
}

console.log(`Done! Ready for Capacitor sync (${langsArg} / ${mediaArg}).`);
