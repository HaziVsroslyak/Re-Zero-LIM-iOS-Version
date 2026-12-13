"""Home-screen voices for the shell's home character (docs/notes/launcher.md), as the client's home plays them
(Stella.Scenes.Home2.Voice: TriggerType Touch / IdleTime / OnHome; each action a voice cue with its line in the balloon).

The client got each action's cue and text from the Home server response (HttpRequest.Home.CharaAction: motion, voice,
msg), which was never cached. What is local: each card's voice bank vo_sim_<sound_name>.awb (BattleCard.sound_name in the
cached master data) holding the home cues by name. So:

  1. home models (viewer/src/shell/characters.js ids) -> the cards using that model (BattleCard.live2d_filename) -> their
     banks; a model with none borrows the banks of its family's first model that has some
  2. the cues used (CUES: every home_* cue of the bank: touch, idle, the hour's greeting, the dated greetings, present),
     decoded with vgmstream into archive/voice/vo_sim_home/<bank>__<cue>.wav and as Opus into viewer/public/voice/home/
  3. the balloon text: a Whisper transcript of each clip (analysis/scripts/asr_voices.py, GPU; a candidate, not the
     client's msg), archive/voice/vo_sim_home/asr.json, then the hand fixes in viewer/tools/home_voice_fixes.json
     (rules: [character, regex, replacement] for misheard names and words; clips: {clip: text}) and punctuate();
     the silent placeholder cues are left out
  4. viewer/public/data/home_voices.json: {model: {<kind>: [{v: <file>, t: <text>}]}} (kinds: CUES), text_src asr

Each step skips what exists. usage: extract_home_voices.py [--no-asr] [--limit N]
"""
from concurrent.futures import ThreadPoolExecutor
import argparse, base64, glob, gzip, json, os, re, shutil, subprocess, sys, tempfile, wave

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
ASSETS = os.path.join(ROOT, 'archive', 'files', 'AssetBundle', 'assets')
MASTER = os.path.join(ROOT, 'archive', 'server', 'common_GetBaseData', 'type=Card,key=0.json')
WAVS = os.path.join(ROOT, 'archive', 'voice', 'vo_sim_home')
OUT = os.path.join(ROOT, 'viewer', 'public', 'voice', 'home')
DATA = os.path.join(ROOT, 'viewer', 'public', 'data', 'home_voices.json')
CHARS = os.path.join(ROOT, 'viewer', 'src', 'shell', 'characters.js')
VGM = os.path.join(ROOT, 'tools', 'vgmstream', 'vgmstream-cli.exe')
FFMPEG = os.environ.get('FFMPEG') or shutil.which('ffmpeg') or 'ffmpeg'
ASR = os.path.join(ROOT, 'analysis', 'scripts', 'asr_voices.py')
FIXES = os.path.join(ROOT, 'viewer', 'tools', 'home_voice_fixes.json')
SPEAKERS = os.path.join(WAVS, 'pair_speakers.json')
# The banks are HCA at 96 kbps (48 kHz mono, a few 32 kHz). Opus at 64k re-coded the noise-like high band of breathy and
# sibilant speech audibly (6-20 kHz distortion -12 dB against the HCA decode, 2026-11-19); at 128k, above the source's own
# rate, -19 to -20 dB. The OGGs are re-encoded when this changes (OUT/.bitrate).
BITRATE = '128k'
# Every home cue a card's bank holds (vo_sim_*.acb: 37 cues, 28 of them home_*). The client's server picked among them
# (likeup ones after the bond level rose, growup ones for an awakened card, the dated ones on their day); everything is
# unlocked here, so a touch draws from nrm + likeup + growup, the idle from ignore_nrm + ignore_growup, a greeting from the
# hour's nrm + likeup, and on a dated day its cue greets instead (home_birthday: the player's birthday, a setting).
CUES = {'touch': ['home_nrm01', 'home_nrm02', 'home_nrm03', 'home_likeup01', 'home_likeup02', 'home_likeup03',
                  'home_growup01', 'home_growup02'],
        'idle': ['home_ignore_nrm', 'home_ignore_growup01', 'home_ignore_growup02'],
        'morning': ['home_morning_nrm', 'home_morning_likeup'], 'noon': ['home_noon_nrm', 'home_noon_likeup'],
        'night': ['home_night_nrm', 'home_night_likeup'], 'present': ['home_present'],
        **{d: [f'home_{d}'] for d in ['newyear', 'setsubun', 'valentine', 'whiteday', 'aprilfool', 'tanabata', 'halloween',
                                      'christmas', 'newyeareve', 'birthday']}}
WANT = {c for cs in CUES.values() for c in cs}
family = lambda i: re.match(r'[a-z]+', i).group(0)


def banks_by_model():
    o = json.loads(gzip.decompress(base64.b64decode(json.load(open(MASTER, encoding='utf-8'))['data'])))
    have = {n[7:-4] for n in os.listdir(ASSETS) if n.startswith('vo_sim_') and n.endswith('.awb')}
    by = {}
    for c in sorted(o['BattleCard'], key=lambda c: c['id']):
        if '<BR>' in (c.get('live2d_filename') or ''):
            continue                       # a pair card (pair_banks)
        m = (c.get('live2d_filename') or '').split('AC_')[-1].lower()
        if c.get('sound_name') in have and c['sound_name'] not in by.setdefault(m, []):
            by[m].append(c['sound_name'])
    models = re.findall(r"id: '([a-z0-9_]+)'", open(CHARS, encoding='utf-8').read())
    out = {}
    for m in models:
        b = by.get(m) or next((by[x] for x in models if family(x) == family(m) and by.get(x)), [])
        if b:
            out[m] = b
    return out


def pair_banks():
    """The pair cards (Home2.Voice.IsPairChara): live2d_filename holds two models, '<BR>' between (ラム&レム, スバル&ベアトリス,
    エミリア＆レム), the first at live2d_root2_left and the second at live2d_root2_right. Their banks hold each home cue in parts
    (home_nrm01_1, _2: PairVoiceControl plays a line's cues in turn). {pair id (characters.js `pair:`): (bank, [models])}"""
    o = json.loads(gzip.decompress(base64.b64decode(json.load(open(MASTER, encoding='utf-8'))['data'])))
    ids = {(a, b): i for i, a, b in re.findall(r"id: '([a-z0-9_]+)'[^}]*?pair: \['([a-z0-9_]+)', '([a-z0-9_]+)'\]",
                                                open(CHARS, encoding='utf-8').read())}
    out = {}
    for c in sorted(o['BattleCard'], key=lambda c: c['id']):
        f = c.get('live2d_filename') or ''
        if '<BR>' in f and c.get('sound_name'):
            ms = tuple(x.split('AC_')[-1].lower() for x in f.split('<BR>'))
            if ms in ids:
                out.setdefault(ids[ms], (c['sound_name'], list(ms)))
    return out


PART_WANT = {f'{c}_{n}' for c in WANT for n in (1, 2, 3)}


def decode(bank, want=WANT):
    """the wanted cues of one bank -> WAVS/<bank>__<cue>.wav"""
    if all(os.path.exists(os.path.join(WAVS, f'{bank}__{c}.wav')) for c in want if c[-2:] != '_3'):
        return
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([VGM, '-S', '0', '-o', os.path.join(tmp, '?n.wav'), os.path.join(ASSETS, f'vo_sim_{bank}.awb')],
                       capture_output=True)
        # a stream can carry several cue names, '; ' between (ramrem001: 'home_nrm01; home_nrm01_1', the part named
        # after the whole line too)
        for name in os.listdir(tmp):
            for c in name[:-4].split('; '):
                if c in want:
                    shutil.copy(os.path.join(tmp, name), os.path.join(WAVS, f'{bank}__{c}.wav'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-asr', action='store_true')
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    os.makedirs(WAVS, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    models = banks_by_model()
    if a.limit:
        models = dict(list(models.items())[:a.limit])
    pairs = {} if a.limit else pair_banks()
    banks = sorted({b for bs in models.values() for b in bs})
    print(f'-- {len(models)} home models, {len(banks)} voice banks, {len(pairs)} pairs', flush=True)
    for b in banks:
        decode(b)
    for b, _ in pairs.values():
        decode(b, PART_WANT)
    banks += sorted({b for b, _ in pairs.values()})
    wavs = sorted(f for f in glob.glob(os.path.join(WAVS, '*.wav')) if os.path.basename(f).split('__')[0] in banks)
    mark = os.path.join(OUT, '.bitrate')
    stale = (open(mark).read().strip() if os.path.exists(mark) else '64k') != BITRATE

    def encode(w):
        ogg = os.path.join(OUT, os.path.basename(w)[:-4] + '.ogg')
        if stale or not os.path.exists(ogg):
            subprocess.run([FFMPEG, '-v', 'error', '-y', '-i', w, '-c:a', 'libopus', '-b:a', BITRATE, ogg], check=True)
    with ThreadPoolExecutor(os.cpu_count() or 4) as ex:
        list(ex.map(encode, wavs))
    open(mark, 'w').write(BITRATE)
    print(f'-- {len(wavs)} clips decoded', flush=True)
    asr_file = os.path.join(WAVS, 'asr.json')
    if not a.no_asr:
        # only this script's clips (the folder can hold others): asr_voices.py skips what asr.json already has
        subprocess.run([sys.executable, '-I', '-X', 'utf8', ASR, asr_file, WAVS], check=True)
    asr = json.load(open(asr_file, encoding='utf-8')) if os.path.exists(asr_file) else {}
    fixes = json.load(open(FIXES, encoding='utf-8')) if os.path.exists(FIXES) else {}
    rules = [(f, re.compile(p), r) for f, p, r in fixes.get('rules', [])]
    used = set()

    def text(k, fam=None):
        if k in fixes.get('clips', {}):
            return fixes['clips'][k]
        t, fam = asr.get(k, {}).get('text', ''), fam or family(k)
        for _ in range(2):   # a rule may only match after another has run
            for i, (f, p, r) in enumerate(rules):
                if f in ('*', fam) and p.search(t):
                    t = p.sub(r, t)
                    used.add(i)
        return punctuate(t)

    silent = {k for k in asr if silent_wav(os.path.join(WAVS, k + '.wav'))}
    data = {}
    for m, bs in models.items():
        e = {}
        for kind, cues in CUES.items():
            e[kind] = [{'v': f'{b}__{c}', 't': text(f'{b}__{c}')}
                       for b in bs for c in cues
                       if os.path.exists(os.path.join(OUT, f'{b}__{c}.ogg')) and f'{b}__{c}' not in silent]
        if any(e.values()):
            data[m] = e
    # a pair's line: its parts in order, each said by one of the two (who: 0 left, 1 right). The client had the speaker of
    # each part from the server (CharaAction motion positions), which was not kept: pair_speakers.py tells the two voices
    # apart (archive/voice/vo_sim_home/pair_speakers.json), and home_voice_fixes.json `speakers` ({clip: 0|1}) wins
    found = json.load(open(SPEAKERS, encoding='utf-8')) if os.path.exists(SPEAKERS) else {}
    who = lambda k, i: fixes.get('speakers', {}).get(k, found.get(k, {}).get('who', i % 2))
    for pid, (b, ms) in pairs.items():
        e = {}
        for kind, cues in CUES.items():
            e[kind] = []
            for c in cues:
                ks = [f'{b}__{c}_{n}' for n in (1, 2, 3) if os.path.exists(os.path.join(OUT, f'{b}__{c}_{n}.ogg'))]
                ks = [k for k in ks if k not in silent]
                if ks:
                    e[kind].append({'parts': [{'v': k, 'who': who(k, i), 't': text(k, family(ms[who(k, i)]))}
                                              for i, k in enumerate(ks)]})
        if any(e.values()):
            data[pid] = e
    json.dump({'text_src': 'asr', 'models': data}, open(DATA, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    flat = [p for e in data.values() for v in e.values() for x in v for p in x.get('parts', [x])]
    n = len(flat)
    blank = sum(1 for x in flat if not x['t'])
    print(f'-- home_voices.json: {len(data)} models, {n} clips, {blank} without text, {len(silent)} silent clips left out',
          flush=True)
    if rules and not a.limit:
        unused = [fixes['rules'][i] for i in range(len(rules)) if i not in used]
        print(f'-- fixes: {len(used)} of {len(rules)} rules applied' + (f'; unused: {unused}' if unused else ''), flush=True)


def silent_wav(path):
    """a cue the bank holds as a placeholder: all-zero samples (17 of them, all 0.5 s; Whisper made up a line for each)"""
    if not os.path.exists(path):
        return False
    with wave.open(path) as w:
        return not any(w.readframes(w.getnframes()).strip(b'\0'))


def punctuate(t):
    """the transcript's punctuation as the game writes its lines: full-width ? and !, a pause where Whisper left a space
    (a line spaced word by word is joined up), and a closing 。 where the line ends without a mark"""
    q, x = '？', '！'   # full-width ? !
    t = t.strip().replace('?', q).replace('!', x)
    if t.count(' ') >= 6 and t.count(' ') > len(t) / 6:
        t = t.replace(' ', '')
    t = re.sub(rf'(?<=[^\sA-Za-z0-9、。{q}{x}…])\s+(?=[^\sA-Za-z0-9])', '、', t)
    t = re.sub(rf'(?<=[、。{q}{x}…])\s+', '', t)
    t = re.sub(r'\s+', ' ', t).replace('、' + q, q).replace('、' + x, x)
    if t and not re.search(rf'[。{q}{x}…〜ー~♪」』).]$', t):     # (. : a line ending in English, 'Thank you.')
        t += '。'
    return t


if __name__ == '__main__':
    main()
