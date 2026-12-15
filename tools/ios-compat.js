// Runtime iOS compatibility, fullscreen layout, font-size control & in-app translation updater.
// Tracked in tools/ios-compat.js so both GitHub Actions Capacitor IPA and serve.mjs include it.
(() => {
  const isIOS = /iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isTouch = 'ontouchstart' in window || navigator.maxTouchPoints > 0;

  // =========================================================================
  // 0. Hooks called from the patched game bundle (tools/ios_patches.mjs)
  // =========================================================================
  // Touch -> PIXI button: 1 finger = 0 (advance / press), 2 fingers = 1 (ReCollectioN: hide UI), reported once
  let multi = false, multiSent = false;
  globalThis.__rzBtn = e => {
    const n = e && e.touches ? e.touches.length : 0;
    if (e.type === 'touchstart') {
      if (n >= 2) {
        if (!multi) { multi = true; multiSent = false; }
        if (!multiSent) { multiSent = true; return 1; }
      }
      return 0;
    }
    if (e.type === 'touchend' || e.type === 'touchcancel') {
      const b = multi ? 1 : 0;
      if (n === 0) { multi = false; multiSent = false; }
      return b;
    }
    return multi ? 1 : 0;
  };
  // Finger wobble allowed on a button press (stage px); the desktop value stays 12
  globalThis.__rzTapTol = isTouch ? 45 : 12;

  // Anime clips on iOS:
  // 1) In Capacitor iOS (.ipa), use NativeMovie (native Apple AVPlayer reading file:// directly from the app bundle —
  //    completely bypasses WKURLSchemeHandler black-screen & missing-ended bugs).
  // 2) In Safari over Wi-Fi, use a DOM <video> overlay with a visible Skip button and stall/videoWidth watchdog.
  if (isIOS) {
    globalThis.__rzPlayMovie = (stage, name, geometry, onEnd) => {
      stage.stopMovie();
      const nativeMovie = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.NativeMovie;

      if (nativeMovie && typeof nativeMovie.play === 'function') {
        const v = document.createElement('video');
        v.__nativeTime = 0;
        try {
          Object.defineProperty(v, 'currentTime', {
            get: () => v.__nativeTime,
            set: val => { v.__nativeTime = Number(val) || 0; },
            configurable: true,
          });
        } catch {}

        let done = false;
        let timeListener = null;
        const removeListener = () => {
          const l = timeListener;
          timeListener = null;
          if (l && typeof l.remove === 'function') { try { l.remove(); } catch {} }
        };
        const finish = () => {
          if (done) return;
          done = true;
          removeListener();
          if (stage.movie === v) stage.stopMovie();
          if (onEnd) onEnd();
        };

        v.__release = () => {
          removeListener();
          try { nativeMovie.stop().catch(() => {}); } catch {}
        };

        if (typeof nativeMovie.addListener === 'function') {
          Promise.resolve(nativeMovie.addListener('time', ev => {
            if (ev && typeof ev.currentTime === 'number') v.__nativeTime = ev.currentTime;
          })).then(handle => {
            if (done) { try { handle && handle.remove && handle.remove(); } catch {} }
            else timeListener = handle;
          }).catch(() => {});
        }

        stage.movie = v;
        if (stage.onMovieChange) stage.onMovieChange.call(stage);
        nativeMovie.play({
          name: String(name || ''),
          ext: (globalThis.__REZELOS_VIDEO_EXT || '.mp4').replace(/^\./, ''),
        }).then(finish, finish);
        return v;
      }

      // Fallback for Safari over Wi-Fi (non-Capacitor): DOM <video> + explicit Skip button + stall detector
      const wrap = document.createElement('div');
      wrap.style.cssText = 'position:absolute;inset:0;background:#000;z-index:20;display:flex;align-items:center;justify-content:center;';
      const v = document.createElement('video');
      v.src = `/movie/${name}${globalThis.__REZELOS_VIDEO_EXT || '.webm'}`;
      v.playsInline = true;
      v.setAttribute('playsinline', '');
      v.setAttribute('webkit-playsinline', '');
      v.preload = 'auto';
      v.style.cssText = 'width:100%;height:100%;object-fit:contain;pointer-events:none;';
      const skip = document.createElement('button');
      skip.type = 'button';
      skip.textContent = 'Пропустить ▸▸';
      skip.style.cssText = 'position:absolute;right:14px;bottom:calc(16px + env(safe-area-inset-bottom));z-index:21;padding:8px 14px;border-radius:18px;border:1px solid rgba(255,255,255,0.35);background:rgba(18,14,28,0.75);color:#fff;font:600 14px/1 system-ui,-apple-system,sans-serif;touch-action:manipulation;';
      wrap.appendChild(v);
      wrap.appendChild(skip);
      (document.getElementById('stage') || document.body).appendChild(wrap);

      let done = false;
      let stallTicks = 0;
      let lastTime = -1;
      let startTs = performance.now();
      let watchdog = 0;
      const cleanupDom = () => {
        clearInterval(watchdog);
        if (wrap.parentNode) wrap.parentNode.removeChild(wrap);
      };
      const finish = () => {
        if (done) return;
        done = true;
        cleanupDom();
        if (stage.movie === v) stage.stopMovie();
        if (onEnd) onEnd();
      };
      v.__release = cleanupDom;
      skip.addEventListener('click', e => { e.stopPropagation(); finish(); });
      v.onended = finish;
      v.onerror = finish;
      watchdog = setInterval(() => {
        if (done || stage.movie !== v || !wrap.isConnected) { clearInterval(watchdog); return; }
        const elapsed = performance.now() - startTs;
        if (elapsed > 4000 && v.videoWidth === 0 && v.currentTime < 0.05) { finish(); return; }
        if (Math.abs(v.currentTime - lastTime) < 0.01) {
          stallTicks++;
          if (stallTicks >= 4) finish();
        } else {
          stallTicks = 0;
          lastTime = v.currentTime;
        }
      }, 1000);
      v.play().catch(() => {
        if (done || stage.movie !== v) return;
        v.muted = true;
        v.play().catch(finish);
      });
      stage.movie = v;
      if (stage.onMovieChange) stage.onMovieChange.call(stage);
      return v;
    };
  }

  // =========================================================================
  // 1. In-App Translation Overlay Cache (IndexedDB + fetch('/i18n/...') hook)
  // =========================================================================
  const DB_NAME = 'rezelos-i18n-updates';
  const STORE = 'files';
  const FEED_URL = 'https://github.com/Jokerister/ReCollectioN/releases/latest/download/feed.json';
  const VER_KEY = 'rezelos.i18nVersion';

  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function idbGet(key) {
    try {
      const db = await openDb();
      return await new Promise((res, rej) => {
        const tx = db.transaction(STORE, 'readonly');
        const r = tx.objectStore(STORE).get(key);
        r.onsuccess = () => res(r.result ?? null);
        r.onerror = () => rej(r.error);
      });
    } catch { return null; }
  }

  async function idbPutMany(entries) {
    const db = await openDb();
    return await new Promise((res, rej) => {
      const tx = db.transaction(STORE, 'readwrite');
      const st = tx.objectStore(STORE);
      for (const [k, v] of entries) st.put(v, k);
      tx.oncomplete = () => res();
      tx.onerror = () => rej(tx.error);
    });
  }

  // Intercept /i18n/... fetches so downloaded translation updates override bundled files offline
  const origFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    try {
      const rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
      const u = new URL(rawUrl, location.href);
      if (u.pathname.startsWith('/i18n/') && (!init || !init.method || init.method === 'GET')) {
        const cached = await idbGet(u.pathname);
        if (cached != null) {
          return new Response(cached, {
            status: 200,
            headers: { 'Content-Type': 'application/json; charset=utf-8' },
          });
        }
      }
    } catch {}
    return origFetch(input, init);
  };

  // Minimal zero-dependency ZIP reader using native DecompressionStream('deflate-raw') (iOS 16.4+)
  async function extractI18nFromZip(buf, allowedLangs) {
    const bytes = new Uint8Array(buf);
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let eocd = -1;
    for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65558); i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error('Invalid ZIP archive');
    const cdSize = dv.getUint32(eocd + 12, true);
    const cdOff = dv.getUint32(eocd + 16, true);
    const dec = new TextDecoder();
    const out = [];
    let pos = cdOff;
    const end = cdOff + cdSize;
    while (pos < end) {
      if (dv.getUint32(pos, true) !== 0x02014b50) break;
      const method = dv.getUint16(pos + 10, true);
      const compSize = dv.getUint32(pos + 20, true);
      const nameLen = dv.getUint16(pos + 28, true);
      const extraLen = dv.getUint16(pos + 30, true);
      const commentLen = dv.getUint16(pos + 32, true);
      const localOff = dv.getUint32(pos + 42, true);
      const name = dec.decode(bytes.subarray(pos + 46, pos + 46 + nameLen)).replace(/\\/g, '/');
      pos += 46 + nameLen + extraLen + commentLen;

      const m = /(?:^|\/)Update\/(i18n\/.+)$/i.exec(name);
      if (!m || name.endsWith('/')) continue;
      const rel = m[1]; // e.g. i18n/ru/ui.json or i18n/manifest.json
      const parts = rel.split('/');
      if (parts.length >= 3 && allowedLangs && !allowedLangs.includes(parts[1])) continue;

      const lNameLen = dv.getUint16(localOff + 26, true);
      const lExtraLen = dv.getUint16(localOff + 28, true);
      const dataStart = localOff + 30 + lNameLen + lExtraLen;
      const slice = bytes.subarray(dataStart, dataStart + compSize);
      let plain;
      if (method === 0) {
        plain = slice;
      } else if (method === 8) {
        const ds = new DecompressionStream('deflate-raw');
        const w = ds.writable.getWriter();
        w.write(slice);
        w.close();
        plain = new Uint8Array(await new Response(ds.readable).arrayBuffer());
      } else {
        continue;
      }
      out.push(['/' + rel, dec.decode(plain)]);
    }
    return out;
  }

  async function nativeHttpGet(url, responseType = 'json') {
    const capHttp = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.CapacitorHttp;
    if (capHttp && typeof capHttp.get === 'function') {
      const res = await capHttp.get({ url, responseType: responseType === 'arraybuffer' ? 'blob' : 'text' });
      if (res.status < 200 || res.status >= 300) throw new Error('HTTP ' + res.status);
      if (responseType === 'json') return typeof res.data === 'string' ? JSON.parse(res.data) : res.data;
      // CapacitorHttp returns base64 string for blob
      const bin = atob(res.data);
      const arr = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
      return arr.buffer;
    }
    const r = await origFetch(url);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return responseType === 'json' ? await r.json() : await r.arrayBuffer();
  }

  async function checkAndUpdateTranslations(statusEl) {
    try {
      statusEl.textContent = 'Проверка...';
      const feed = await nativeHttpGet(FEED_URL, 'json');
      const ver = feed && feed.addOn && feed.addOn.version;
      const archive = feed && feed.addOn && feed.addOn.archive;
      if (!ver || !archive || !archive.url) throw new Error('Неверный feed.json');
      const cur = localStorage.getItem(VER_KEY) || '';
      if (cur === ver) {
        statusEl.textContent = 'Актуально (v' + ver + ')';
        return;
      }
      let zipUrl = archive.url;
      if (!/^https?:\/\//i.test(zipUrl)) {
        const base = FEED_URL.slice(0, FEED_URL.lastIndexOf('/'));
        zipUrl = base + '/' + zipUrl.split('/').pop();
      }
      statusEl.textContent = 'Загрузка v' + ver + '...';
      const buf = await nativeHttpGet(zipUrl, 'arraybuffer');
      statusEl.textContent = 'Распаковка...';
      const entries = await extractI18nFromZip(buf, globalThis.__REZELOS_LANGS || null);
      if (!entries.length) throw new Error('Файлы перевода не найдены');
      await idbPutMany(entries);
      localStorage.setItem(VER_KEY, ver);
      statusEl.textContent = 'Готово! Перезапуск...';
      setTimeout(() => location.reload(), 600);
    } catch (err) {
      statusEl.textContent = 'Ошибка: ' + (err && err.message ? err.message : String(err));
    }
  }

  // =========================================================================
  // 2. Font Size Control (Aa pill)
  // =========================================================================
  const FONT_KEY = 'rezelos.fontScale';
  const clampScale = v => Math.round(Math.min(1.15, Math.max(0.65, v)) * 100) / 100;
  let savedScale = parseFloat(localStorage.getItem(FONT_KEY) || '');
  if (!Number.isFinite(savedScale)) savedScale = 0.88;
  globalThis.__rezelosFontScale = clampScale(savedScale);
  globalThis.__rezelosTexts = new Set();

  function applyFontScale(next) {
    globalThis.__rezelosFontScale = clampScale(next);
    try { localStorage.setItem(FONT_KEY, String(globalThis.__rezelosFontScale)); } catch {}
    for (const d of Array.from(globalThis.__rezelosTexts)) {
      if (!d || !d.view || d.view.destroyed) {
        globalThis.__rezelosTexts.delete(d);
        continue;
      }
      if (d.full) {
        try {
          d.lay = d.layout(d.full);
          d.reveal(d.shown ?? Infinity);
        } catch {}
      }
    }
  }

  // Lightweight error banner if an uncaught exception happens on mobile
  function showErrToast(msg) {
    let el = document.getElementById('rezelos-err-toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'rezelos-err-toast';
      el.style.cssText = 'position:fixed;left:10px;right:10px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:999;background:rgba(120,20,30,0.92);color:#fff;padding:8px 12px;border-radius:10px;font:12px/1.35 system-ui,sans-serif;word-break:break-word;';
      el.addEventListener('click', () => el.remove());
      (document.body || document.documentElement).appendChild(el);
    }
    el.textContent = 'Ошибка: ' + msg;
  }
  window.addEventListener('error', e => { if (e && e.message) showErrToast(e.message); });
  window.addEventListener('unhandledrejection', e => {
    const r = e && e.reason;
    if (r) showErrToast(r.message || String(r));
  });

  function mountControlPanel() {
    if (document.getElementById('rezelos-font-ctl')) return;
    const style = document.createElement('style');
    style.textContent = `
      #rezelos-font-ctl {
        position: fixed;
        top: calc(8px + env(safe-area-inset-top));
        left: calc(8px + env(safe-area-inset-left));
        z-index: 90;
        display: flex;
        align-items: flex-start;
        gap: 6px;
        font: 600 13px/1 system-ui, -apple-system, sans-serif;
        color: #f3effc;
        touch-action: manipulation;
        user-select: none;
        -webkit-user-select: none;
      }
      #rezelos-font-btn {
        width: 34px;
        height: 34px;
        padding: 0;
        border-radius: 50%;
        border: 1px solid rgba(255,255,255,0.28);
        background: rgba(18, 14, 28, 0.55);
        color: #f3effc;
        font: 700 13px/1 system-ui, -apple-system, sans-serif;
        opacity: 0.55;
        transition: opacity .15s ease;
      }
      #rezelos-font-ctl.open #rezelos-font-btn,
      #rezelos-font-btn:active { opacity: 1; }
      #rezelos-font-panel {
        display: none;
        flex-direction: column;
        gap: 8px;
        padding: 10px 12px;
        border-radius: 14px;
        border: 1px solid rgba(255,255,255,0.22);
        background: rgba(18, 14, 28, 0.92);
        box-shadow: 0 4px 16px rgba(0,0,0,0.5);
      }
      #rezelos-font-ctl.open #rezelos-font-panel { display: flex; }
      #rezelos-font-panel .row {
        display: flex;
        align-items: center;
        gap: 8px;
      }
      #rezelos-font-panel button {
        min-width: 28px;
        height: 28px;
        padding: 0 9px;
        border-radius: 14px;
        border: 1px solid rgba(255,255,255,0.22);
        background: #2c2440;
        color: #fff;
        font: 600 12px/1 system-ui, -apple-system, sans-serif;
      }
      #rezelos-font-panel input[type=range] {
        width: 96px;
        accent-color: #ff3688;
      }
      #rezelos-font-val {
        min-width: 38px;
        text-align: center;
        font-variant-numeric: tabular-nums;
      }
      #rezelos-upd-status {
        font-size: 11px;
        color: #b9a8ea;
      }
      html.rezelos-fill body.play #stage-wrap { padding: 0 !important; width: 100vw !important; height: 100dvh !important; }
      html.rezelos-fill body.play #stage,
      html.rezelos-fill body.play.wide-stage #stage {
        width: 100vw !important; height: 100dvh !important; max-height: 100dvh !important; aspect-ratio: auto !important;
      }
      html.rezelos-fill body.play #stage canvas { width: 100% !important; height: 100% !important; }
    `;
    (document.head || document.documentElement).appendChild(style);

    const wrap = document.createElement('div');
    wrap.id = 'rezelos-font-ctl';
    wrap.innerHTML = `
      <button id="rezelos-font-btn" type="button" title="Настройки iOS">Aa</button>
      <div id="rezelos-font-panel">
        <div class="row">
          <button id="rezelos-font-dec" type="button">−</button>
          <input id="rezelos-font-range" type="range" min="65" max="115" step="1">
          <button id="rezelos-font-inc" type="button">+</button>
          <span id="rezelos-font-val"></span>
        </div>
        <div class="row">
          <button id="rezelos-fill-btn" type="button"></button>
          <button id="rezelos-upd-btn" type="button">Обновить перевод</button>
        </div>
        <span id="rezelos-upd-status"></span>
      </div>
    `;
    const stop = e => e.stopPropagation();
    for (const ev of ['touchstart', 'touchend', 'pointerdown', 'pointerup', 'click']) {
      wrap.addEventListener(ev, stop);
    }

    const btn = wrap.querySelector('#rezelos-font-btn');
    const range = wrap.querySelector('#rezelos-font-range');
    const val = wrap.querySelector('#rezelos-font-val');
    const fillBtn = wrap.querySelector('#rezelos-fill-btn');
    const updBtn = wrap.querySelector('#rezelos-upd-btn');
    const updStatus = wrap.querySelector('#rezelos-upd-status');
    let fillOn = localStorage.getItem('rezelos.fillScreen') === '1';
    const applyFill = v => {
      fillOn = !!v;
      try { localStorage.setItem('rezelos.fillScreen', fillOn ? '1' : '0'); } catch {}
      document.documentElement.classList.toggle('rezelos-fill', fillOn);
    };
    applyFill(fillOn);

    const sync = () => {
      const pct = Math.round(globalThis.__rezelosFontScale * 100);
      range.value = String(pct);
      val.textContent = pct + '%';
      fillBtn.textContent = fillOn ? 'Экран: Полный' : 'Экран: 3:4';
    };
    sync();

    btn.addEventListener('click', () => wrap.classList.toggle('open'));
    range.addEventListener('input', () => { applyFontScale(+range.value / 100); sync(); });
    wrap.querySelector('#rezelos-font-dec').addEventListener('click', () => { applyFontScale(globalThis.__rezelosFontScale - 0.04); sync(); });
    wrap.querySelector('#rezelos-font-inc').addEventListener('click', () => { applyFontScale(globalThis.__rezelosFontScale + 0.04); sync(); });
    fillBtn.addEventListener('click', () => { applyFill(!fillOn); sync(); });
    updBtn.addEventListener('click', () => checkAndUpdateTranslations(updStatus));
    document.body.appendChild(wrap);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountControlPanel, { once: true });
  } else {
    mountControlPanel();
  }

  // =========================================================================
  // 3. iOS / iPadOS WebKit Runtime Fixes
  // =========================================================================
  if (!isIOS) return;

  // Cap Live2D Cubism Core heap to 32 MB (avoids iOS Jetsam tab/app crashes)
  try {
    const u = new URL(location.href);
    if (!u.searchParams.has('cubismmb')) {
      u.searchParams.set('cubismmb', '32');
      history.replaceState(null, '', u.toString());
    }
  } catch {}

  // Disable preserveDrawingBuffer & antialias on WebGL (reduces Metal GPU freezes)
  const origGetContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, attrs) {
    if (type === 'webgl' || type === 'webgl2' || type === 'experimental-webgl') {
      const next = Object.assign({}, attrs || {}, {
        preserveDrawingBuffer: false,
        antialias: false,
        powerPreference: 'default',
      });
      return origGetContext.call(this, type, next);
    }
    return origGetContext.call(this, type, attrs);
  };

  // Bypass buggy WebKit AudioContext.createMediaElementSource() that randomly mutes voices
  const AC = window.AudioContext || window.webkitAudioContext;
  if (AC && AC.prototype) {
    AC.prototype.createMediaElementSource = function () {
      throw new Error('Disabled on iOS Safari to prevent WebKit audio muting');
    };
  }

  // Guard unsupported Fullscreen API on iPhone
  if (!Element.prototype.requestFullscreen) {
    Element.prototype.requestFullscreen = () => Promise.resolve();
  }
  if (!Document.prototype.exitFullscreen) {
    Document.prototype.exitFullscreen = () => Promise.resolve();
  }

  const iosStyle = document.createElement('style');
  iosStyle.textContent = `
    html, body {
      overscroll-behavior: none !important;
      touch-action: none !important;
      -webkit-tap-highlight-color: transparent !important;
      -webkit-touch-callout: none !important;
      -webkit-user-select: none !important;
      user-select: none !important;
    }
    /* The game is drawn at 3:4: the frame fills the phone's width and the bands above and below show the
       scene's blurred background (ReCollectioN's ambient layer) instead of black; a lighter blur for the GPU */
    #ambient-bg .ab-layer {
      filter: blur(18px) saturate(1.15) brightness(.45) !important;
    }
    body.play #stage-wrap {
      height: 100dvh !important;
    }
    body.play #stage {
      width: min(100vw, 75dvh) !important;
      max-height: 100dvh !important;
    }
    #picview .pv-title {
      padding-top: calc(18px + env(safe-area-inset-top)) !important;
    }
    #picview .pv-bar {
      bottom: calc(18px + env(safe-area-inset-bottom)) !important;
    }
  `;
  (document.head || document.documentElement).appendChild(iosStyle);

  for (const ev of ['gesturestart', 'gesturechange', 'gestureend']) {
    document.addEventListener(ev, e => e.preventDefault(), { passive: false });
  }
})();
