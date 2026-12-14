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
import { patchBundle } from './ios_patches.mjs';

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

// Anime clips: iOS plays H.264 .mp4 reliably (WebM/VP9 is not guaranteed in WKWebView). If the movies were
// converted (tools/convert_ios_media.mjs --video-only), ship only the .mp4 and point the player at it.
const movieDir = path.join(ROOT, 'public', 'movie');
const hasMp4Movies = fs.existsSync(movieDir) && fs.readdirSync(movieDir).some(f => f.toLowerCase().endsWith('.mp4'));
const VIDEO_EXT = hasMp4Movies ? '.mp4' : '.webm';
console.log(`  Movie format: ${VIDEO_EXT}`);

// Optionally copy public/ assets (for standalone offline IPA bundling)
if (withAssets) {
  copyDir(path.join(ROOT, 'public'), OUT, (fullPath, entry) => {
    if (entry.isDirectory()) return true;
    const ext = path.extname(fullPath).toLowerCase();
    if (ext === '.webm' && fs.existsSync(fullPath.slice(0, -5) + '.mp4')) return false;
    if (mediaArg === 'compat' && ext === '.ogg' && fs.existsSync(fullPath.slice(0, -4) + '.m4a')) return false;
    if (mediaArg === 'native184' && ext === '.m4a') return false;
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
  `<script>globalThis.__REZELOS_MEDIA_MODE = ${JSON.stringify(mediaArg)}; globalThis.__REZELOS_LANGS = ${JSON.stringify(LANGS)}; globalThis.__REZELOS_VIDEO_EXT = ${JSON.stringify(VIDEO_EXT)};</script>`,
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
    const src = fs.readFileSync(p, 'utf8');
    if (!/playMovie\(/.test(src)) continue;                 // not the main game bundle
    const { js, results, failed } = patchBundle(src, { langs: LANGS, compatAudio: mediaArg === 'compat' });
    console.log(`  Patched ${name}: ` + Object.entries(results).map(([k, r]) => `${k}=${r.hit ? 'OK' : 'MISS'}`).join(', '));
    if (failed.length) {
      console.error(`ERROR: patches did not apply to ${name}: ${failed.join(', ')}. The Add-On bundle changed; update tools/ios_patches.mjs.`);
      process.exit(1);
    }
    fs.writeFileSync(p, js, 'utf8');
  }
}

console.log(`Done! Ready for Capacitor sync (${langsArg} / ${mediaArg}).`);
