"""Small pictures for the shell's select screens (docs/notes/launcher.md), so they open without loading scenario files or
full-size backgrounds:

  viewer/public/data/section_bgs.json   {section id: the first background its file shows} (what the shell's sectionBg()
                                        reads from the section file: the first line with a bg_picture)
  viewer/public/bg_thumb/<bg>.jpg       each of those backgrounds and the home backgrounds (home_bgs.json), 512 on the long
                                        side (the backgrounds are 2048 x 2048 PNGs, about 2 MB each)
  viewer/public/data/model_faces.json   {home model id: card face thumbnail} (gallery/thumb, extract_gallery.py): the
                                        lowest-numbered card drawn with that Live2D model (BattleCard.live2d_filename in the
                                        cached master data), else one of its family's; the home-character list's icons

The chapter select's 22 chapter pictures and a chapter's section cards fetched one scenario file each (up to 1.4 MB) and
decoded a full background each: the first visit to either screen stalled. Run after build_data.py (new sections) and
extract_gallery.py (home backgrounds); skips thumbnails that are newer than their background.

usage: extract_thumbs.py
"""
import base64, gzip, json, os, re

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
PUB = os.path.join(ROOT, 'viewer', 'public')
DATA = os.path.join(PUB, 'data')
BG = os.path.join(PUB, 'bg')
OUT = os.path.join(PUB, 'bg_thumb')
SIDE = 512
MASTER = os.path.join(ROOT, 'archive', 'server', 'common_GetBaseData', 'type=Card,key=0.json')
CHARS = os.path.join(ROOT, 'viewer', 'src', 'shell', 'characters.js')
THUMBS = os.path.join(PUB, 'gallery', 'thumb')


def model_faces():
    o = json.loads(gzip.decompress(base64.b64decode(json.load(open(MASTER, encoding='utf-8'))['data'])))
    have = set(os.listdir(THUMBS)) if os.path.isdir(THUMBS) else set()
    by = {}
    for c in sorted(o['BattleCard'], key=lambda c: c['id']):
        m = (c.get('live2d_filename') or '').split('AC_')[-1].lower()
        f = f"{c['id']}a.jpg"
        if m and f in have:
            by.setdefault(m, f[:-4])
    models = re.findall(r"id: '([a-z0-9_]+)'", open(CHARS, encoding='utf-8').read())
    fam = lambda i: re.match(r'[a-z]+', i).group(0)
    out = {}
    for m in models:
        f = (by.get(m) or next((by[x] for x in models if fam(x) == fam(m) and by.get(x)), None)
             or next((v for k, v in by.items() if fam(k) == fam(m)), None))
        if f:
            out[m] = f
    return out, len(models)


def first_bg(path):
    try:
        lines = json.load(open(path, encoding='utf-8'))
    except (OSError, ValueError):
        return None
    lines = lines.get('lines', lines) if isinstance(lines, dict) else lines
    # the first picture past the plain black / white a section fades in from (439 sections open on adv_bg001_black, which
    # left the event chapters' cells and backgrounds black); a section with nothing else keeps the plain one
    names = [b for b in ((x.get('bg_picture') or '').strip() for x in lines) if b]
    return next((b for b in names if b not in PLAIN), names[0] if names else None)


PLAIN = {'adv_bg001_black', 'adv_bg001_white'}


def main():
    index = json.load(open(os.path.join(DATA, 'index.json'), encoding='utf-8'))
    bgs = {}
    for ch in index:
        for s in ch['sections']:
            if s.get('file'):
                b = first_bg(os.path.join(DATA, 'scenario', s['file']))
                if b:
                    bgs[str(s['id'])] = b
    json.dump(bgs, open(os.path.join(DATA, 'section_bgs.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    names = set(bgs.values())
    try:
        names |= {b['bg'] for b in json.load(open(os.path.join(DATA, 'home_bgs.json'), encoding='utf-8'))}
    except OSError:
        pass
    os.makedirs(OUT, exist_ok=True)
    made = missing = 0
    for n in sorted(names):
        src, dst = os.path.join(BG, n + '.png'), os.path.join(OUT, n + '.jpg')
        if not os.path.exists(src):
            missing += 1
            continue
        if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
            continue
        im = Image.open(src)
        if im.mode in ('RGBA', 'LA', 'P'):
            im = im.convert('RGBA')
            flat = Image.new('RGB', im.size, (0, 0, 0))
            flat.paste(im, mask=im.split()[3])
            im = flat
        else:
            im = im.convert('RGB')
        im.thumbnail((SIDE, SIDE), Image.LANCZOS)
        im.save(dst, quality=85)
        made += 1
    print(f'-- section_bgs.json: {len(bgs)} sections; {len(names)} backgrounds, {made} thumbnails made, {missing} missing')
    faces, n = model_faces()
    json.dump(faces, open(os.path.join(DATA, 'model_faces.json'), 'w', encoding='utf-8'), indent=0)
    print(f'-- model_faces.json: {len(faces)} of {n} home models')


if __name__ == '__main__':
    main()
