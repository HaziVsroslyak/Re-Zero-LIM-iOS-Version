// Version-independent patches for the ReCollectioN Add-On bundle (index-*.js).
// Minified identifiers change with every Add-On release (0.4.3: jt/Ce/Ke, 0.4.5: Vt/De/li ...),
// so every patch is a regex that captures the identifiers it needs. Each patch reports whether it applied.
//
// The iOS behaviour itself lives in tools/ios-compat.js (globalThis.__rzBtn / __rzPlayMovie);
// the bundle only gets thin hooks, so desktop browsers keep the original code paths.

export function patchBundle(js, { langs = null, compatAudio = false } = {}) {
  const results = {};
  const apply = (name, re, fn, required = true) => {
    let hit = false;
    js = js.replace(re, (...m) => { hit = true; return fn(...m); });
    results[name] = { hit, required };
  };

  // 1) Language list (only for 2-language iOS variants)
  if (langs) {
    apply('langs', /const (\w+)=\["ja","en","ru"\]/, (_, id) => `const ${id}=${JSON.stringify(langs)}`);
  }

  // 2) PIXI v6 touch -> button mapping. PIXI sets button=1 (middle click) for every touch, which ReCollectioN
  //    treats as "hide UI". Hook: 1 finger = 0 (play), 2 fingers = 1 (hide UI). Assigned unconditionally, because
  //    WebKit reuses Touch objects between touchstart and touchend (the original typeof check kept stale values).
  apply('touch',
    /typeof (\w)\.button>"u"&&\(\1\.button=(\w)\.touches\.length\?1:0\)/,
    (_, t, e) => `${t}.button=globalThis.__rzBtn?globalThis.__rzBtn(${e}):(${e}.touches.length?1:0)`);

  // 3) Button tap wobble tolerance: 12 stage px is ~4 CSS px on an iPhone, so taps on buttons got cancelled
  apply('tapTolerance',
    /(Math\.hypot\(\w\.data\.global\.x-\w\.x,\w\.data\.global\.y-\w\.y\))>12&&/g,
    (_, h) => `${h}>(globalThis.__rzTapTol||12)&&`);

  // 4) Font scale + auto-shrink so text never leaves its frame
  apply('fontScale',
    /layout\((\w)\)\{const (\w)=this\.c\.m_enableAutoSizing;let (\w)=\(\2\?this\.c\.m_fontSizeMax:this\.c\.m_fontSize\)\|\|this\.c\.m_fontSizeBase\|\|36;const (\w)=\2\?this\.c\.m_fontSizeMin:\3,/,
    (_, t, e, i, n) =>
      `layout(${t}){globalThis.__rezelosTexts&&globalThis.__rezelosTexts.add(this);const ${e}=this.c.m_enableAutoSizing,__sc=globalThis.__rezelosFontScale||1;` +
      `let ${i}=((${e}?this.c.m_fontSizeMax:this.c.m_fontSize)||this.c.m_fontSizeBase||36)*__sc;` +
      `const ${n}=Math.min(${e}?this.c.m_fontSizeMin*__sc:${i},this.h>0&&this.w>0?Math.max(14,${i}*0.65):${i}),`);

  // 5) Anime clips: on iOS WebKit a <video> cannot be uploaded into a WebGL texture (black frame, sound only),
  //    and a failed play() left the black movie layer over the game forever. Hook to a DOM <video> overlay.
  apply('playMovie',
    /playMovie\((\w),(\w),(\w)\)\{/,
    (_, t, e, i) => `playMovie(${t},${e},${i}){if(globalThis.__rzPlayMovie)return globalThis.__rzPlayMovie(this,${t},${e},${i});`);
  apply('stopMovie',
    /stopMovie\(\)\{/,
    () => 'stopMovie(){this.movie&&this.movie.parentNode&&this.movie.parentNode.removeChild(this.movie);');

  // 6) Compat builds (iOS < 18.4): audio files converted to .m4a
  if (compatAudio) {
    let n = 0;
    js = js.replace(/\.ogg([`"'])/g, (_, q) => { n++; return `.m4a${q}`; });
    results.compatAudio = { hit: n > 0, required: true };
  }

  const failed = Object.entries(results).filter(([, r]) => r.required && !r.hit).map(([k]) => k);
  return { js, results, failed };
}
