"""A gallery card's voices, for the picture viewer's voice list (docs/notes/launcher.md, gallery voices).

The client's card screen listed a card's voices from the master data: BattleCardVoice.voice_list (cached,
archive/server/common_GetBaseData/type=Card), 17 entries per card in its order, each a cue and its name (LVアップ, 進化,
ボード開放, ホーム1-3, 待機, バトル開始, スペシャル技1-2, 限界突破, ...) with the 親愛度 level that unlocked it; and the
battle voices under the text table's card_grow_battle_voice_label_<cue> names (バトル開始, 攻撃1, 支援1-5, 被ダメージ, ...).
The cues are in the card's two banks (BattleCard.sound_name): vo_sim_<name> (home_*, train_*, gacha_*) and vo_btl_<name>
(vo_*, some in two takes). Everything is unlocked here.

  1. each gallery card's banks decoded with vgmstream (every stream, by index: a battle cue's takes share a name) into
     archive/voice/vo_card/<bank>/<index>__<cue>.wav; silent placeholder streams are left out
  2. the clips used, as Opus 128k (the voices' rate, convert_media.py) in viewer/public/voice/card/<bank>__<cue>[_<take>].ogg
  3. viewer/public/data/card_voices.json: {card id: {list: [{n: name, v: [files]}], battle: [{c: cue, v: [files]}]}};
     a list entry's files are played in turn (a pair card's home line: one part per speaker), a battle cue's are takes;
     list: the client's voice_list, then 獲得時予告 / 獲得時 (gacha_introduce / gacha_greeting: in every bank, listed by
     the client for one card only); battle: the labelled cues in the text table's order, each with its takes

No transcripts (the clips are not in home_voices.json's Whisper run). Each step skips what exists.
usage: extract_card_voices.py [--limit N]
"""
import argparse, base64, gzip, json, os, re, subprocess, tempfile, wave
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
ASSETS = os.path.join(ROOT, 'archive', 'files', 'AssetBundle', 'assets')
MASTER = os.path.join(ROOT, 'archive', 'server', 'common_GetBaseData', 'type=Card,key=0.json')
WAVS = os.path.join(ROOT, 'archive', 'voice', 'vo_card')
OUT = os.path.join(ROOT, 'viewer', 'public', 'voice', 'card')
GALLERY = os.path.join(ROOT, 'viewer', 'public', 'data', 'gallery.json')
TEXT = os.path.join(ROOT, 'viewer', 'public', 'ui', 'text.json')
DATA = os.path.join(ROOT, 'viewer', 'public', 'data', 'card_voices.json')
VGM = os.path.join(ROOT, 'tools', 'vgmstream', 'vgmstream-cli.exe')
import shutil
FFMPEG = os.environ.get('FFMPEG') or shutil.which('ffmpeg') or 'ffmpeg'
BITRATE = '128k'
GACHA = [('gacha_introduce', '獲得時予告'), ('gacha_greeting', '獲得時')]   # the names the client gave them (card 18402001)


def decode(bank):
    """bank (vo_sim_x / vo_btl_x) -> {cue: [wav, ...]} (takes in stream order), silent streams left out"""
    d = os.path.join(WAVS, bank)
    if not os.path.isdir(d) or not os.listdir(d):
        os.makedirs(d, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([VGM, '-S', '0', '-o', os.path.join(tmp, '?s__?n.wav'), os.path.join(ASSETS, bank + '.awb')],
                           capture_output=True)
            for name in os.listdir(tmp):
                os.replace(os.path.join(tmp, name), os.path.join(d, name))
    takes = {}
    for name in sorted(os.listdir(d), key=lambda n: int(n.split('__')[0])):
        p = os.path.join(d, name)
        if silent(p):
            continue
        for cue in name[:-4].split('__', 1)[1].split('; '):            # a stream can carry several cue names
            takes.setdefault(cue, []).append(p)
    return takes


def silent(p):
    with wave.open(p) as w:
        b = w.readframes(w.getnframes())
    if len(b) < 2000:
        return True
    peak = max(abs(int.from_bytes(b[i:i + 2], 'little', signed=True)) for i in range(0, len(b), 64))
    return peak < 300                                                    # about -40 dB: the placeholder cues


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    o = json.loads(gzip.decompress(base64.b64decode(json.load(open(MASTER, encoding='utf-8'))['data'])))
    cards = {c['id']: c for c in o['BattleCard']}
    lists = {e['card_id']: e['voice_list'] for e in o['BattleCardVoice']}
    text = json.load(open(TEXT, encoding='utf-8'))
    battle_order = [k[len('card_grow_battle_voice_label_'):] for k in text if k.startswith('card_grow_battle_voice_label_')]
    ids = [c['id'] for ch in json.load(open(GALLERY, encoding='utf-8'))['characters'] for c in ch['cards']]
    if a.limit:
        ids = ids[:a.limit]
    os.makedirs(OUT, exist_ok=True)
    banks, jobs, out, missing = {}, {}, {}, []

    def clip(bank, cue, takes):
        files = []
        for i, w in enumerate(takes):
            f = f'{bank}__{cue}' + (f'_{i + 1}' if i else '')
            jobs[os.path.join(OUT, f + '.ogg')] = w
            files.append(f)
        return files

    for cid in ids:
        name = cards.get(cid, {}).get('sound_name')
        if not name:
            continue
        sim = banks.setdefault('vo_sim_' + name, decode('vo_sim_' + name) if os.path.exists(os.path.join(ASSETS, f'vo_sim_{name}.awb')) else {})
        btl = banks.setdefault('vo_btl_' + name, decode('vo_btl_' + name) if os.path.exists(os.path.join(ASSETS, f'vo_btl_{name}.awb')) else {})
        entry = {'list': [], 'battle': []}
        listed = [(x['voice'], x['voice_name']) for x in lists.get(cid, [])]
        for cue, label in listed + [g for g in GACHA if g[0] not in {c for c, _ in listed}]:
            bank, src = ('vo_btl_' + name, btl) if cue.startswith('vo_') else ('vo_sim_' + name, sim)
            # a pair card's home line is in parts, one per speaker (cue_1, cue_2: played in turn, PairVoiceControl)
            parts = [cue] if src.get(cue) else [c for c in (f'{cue}_1', f'{cue}_2', f'{cue}_3') if src.get(c)]
            if parts:
                entry['list'].append({'n': label, 'v': [clip(bank, c, src[c][:1])[0] for c in parts]})
            else:
                missing.append((cid, cue))
        for cue in battle_order:
            if btl.get(cue):
                entry['battle'].append({'c': cue, 'v': clip('vo_btl_' + name, cue, btl[cue])})
        out[str(cid)] = entry

    def encode(item):
        ogg, wav = item
        if not os.path.exists(ogg):
            subprocess.run([FFMPEG, '-v', 'error', '-y', '-i', wav, '-c:a', 'libopus', '-b:a', BITRATE, ogg], check=True)
    with ThreadPoolExecutor(os.cpu_count() or 4) as ex:
        list(ex.map(encode, jobs.items()))
    json.dump(out, open(DATA, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    n_list = [len(e['list']) for e in out.values()]
    n_btl = [len(e['battle']) for e in out.values()]
    print(f'-- {len(out)} cards, {len(banks)} banks, {len(jobs)} clips; list entries {min(n_list)}-{max(n_list)}, '
          f'battle cues {min(n_btl)}-{max(n_btl)}; listed cues not found: {len(missing)} {missing[:8]}')


if __name__ == '__main__':
    main()
