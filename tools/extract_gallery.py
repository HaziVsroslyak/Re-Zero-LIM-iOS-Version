"""Extract the game shell's picture viewer and home-background data from the client's asset bundles (docs/notes/launcher.md):

  1. home backgrounds: the flat home pictures (home_bg001a_memory, home_bg002a_memory_door, home_bg003a_memory_outerrim) into
     viewer/public/bg, and viewer/public/data/home_bgs.json listing every home background the viewer can show: home_bg000's
     flat picture (adv_bg169a_memory), those three, and the home_bg_adv_bg* / home_bg_bg* prefabs whose story background
     is in viewer/public/bg
  2. character cards: cardlarge_<id><a|b> (1260 x 2048) as JPEG, 1440 high, in viewer/public/gallery/card/, and
     cardface_<id><a|b> (512 x 512) as 200 x 200 thumbnails in viewer/public/gallery/thumb/ (cardlarge_<id>c, a partly
     transparent overlay layer, is not a picture of its own and is left out)
  3. memory cards: memorycardlarge_<id> (1920 x 1080) as 1440 wide JPEG, memorycardface_<id> as thumbnails
  4. viewer/public/data/gallery.json: the cards grouped by character, from the cached master data
     (archive/server/common_GetBaseData/type=Card: BattleCard id, name, rarity, card_character_id; BattleCardCharacter name)

Each picture is skipped when its output exists, so a re-run only adds what is missing.

usage: extract_gallery.py [--workers N] [--limit N]     (--limit: the first N cards of each kind, for a test run)
"""
import argparse, base64, gzip, json, os, re, shutil, sys
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
ASSETS = os.path.join(ROOT, 'archive', 'files', 'AssetBundle', 'assets')
PUBLIC = os.path.join(ROOT, 'viewer', 'public')
MASTER = os.path.join(ROOT, 'archive', 'server', 'common_GetBaseData', 'type=Card,key=0.json')
GALLERY = os.path.join(PUBLIC, 'gallery')
UNRELEASED_DIR = os.path.join(ROOT, 'archive', 'external', 'card_gallery_unreleased')

HOME_FLAT = [('home_bg000', 'adv_bg169a_memory'), ('home_bg001', 'home_bg001a_memory'),
             ('home_bg002', 'home_bg002a_memory_door'), ('home_bg003', 'home_bg003a_memory_outerrim')]


def texture(bundle):
    import UnityPy
    env = UnityPy.load(os.path.join(ASSETS, bundle))
    for o in env.objects:
        if o.type.name == 'Texture2D':
            return o.read().image
    return None


def save_jpeg(im, out, *, height=None, width=None, size=None):
    from PIL import Image
    if im.mode in ('RGBA', 'LA'):
        bg = Image.new('RGB', im.size, (0, 0, 0))
        bg.paste(im, mask=im.getchannel('A'))
        im = bg
    im = im.convert('RGB')
    if size:
        im = im.resize((size, size), Image.LANCZOS)
    elif height and im.height > height:
        im = im.resize((round(im.width * height / im.height), height), Image.LANCZOS)
    elif width and im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    tmp = out + '.part'
    im.save(tmp, 'JPEG', quality=86, optimize=True)
    os.replace(tmp, out)


def job(args):
    """(bundle, out, kind) -> (out, error or None)"""
    bundle, out, kind = args
    if os.path.exists(out):
        return out, None
    try:
        im = texture(bundle)
        if im is None:
            return out, 'no texture'
        if kind == 'png':
            im.save(out)
        elif kind == 'card':
            save_jpeg(im, out, height=1440)
        elif kind == 'memory':
            save_jpeg(im, out, width=1440)
        else:
            save_jpeg(im, out, size=200)
        return out, None
    except Exception as e:  # a broken bundle is reported, not fatal
        return out, f'{type(e).__name__}: {e}'


def master():
    o = json.loads(gzip.decompress(base64.b64decode(json.load(open(MASTER, encoding='utf-8'))['data'])))
    cards = {c['id']: c for c in o['BattleCard']}
    chars = {c['id']: c['name'] for c in o['BattleCardCharacter']}
    support = {c['id']: c for c in o['SupportCard']}
    return cards, chars, support


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    names = os.listdir(ASSETS)
    for d in ('card', 'thumb', 'memory'):
        os.makedirs(os.path.join(GALLERY, d), exist_ok=True)
    jobs = []

    # 1. home backgrounds
    bgs = []
    for prefab, pic in HOME_FLAT:
        out = os.path.join(PUBLIC, 'bg', pic + '.png')
        if not os.path.exists(out) and pic + '.png' in names:
            jobs.append((pic + '.png', out, 'png'))
        bgs.append({'id': prefab, 'bg': pic})
    for n in sorted(names):
        m = re.match(r'home_bg_(?:adv_)?(bg\d+\w*?)\.prefab$', n)
        if m and os.path.exists(os.path.join(PUBLIC, 'bg', f'adv_{m.group(1)}.png')):
            bgs.append({'id': n[:-7], 'bg': f'adv_{m.group(1)}'})

    # 2-3. cards
    large = {}
    for n in names:
        m = re.match(r'cardlarge_(\d+)([ab])\.png$', n)
        if m:
            large.setdefault(int(m.group(1)), {})[m.group(2)] = n
    faces = {(int(m.group(1)), m.group(2)): n for n in names for m in [re.match(r'cardface_(\d+)([ab])\.png$', n)] if m}
    memories = sorted(int(m.group(1)) for n in names for m in [re.match(r'memorycardlarge_(\d+)\.png$', n)] if m)
    cards, chars, support = master()
    ids = sorted(i for i in large if i in cards)
    if a.limit:
        ids, memories = ids[:a.limit], memories[:a.limit]
    groups = {}
    for i in ids:
        c = cards[i]
        variants = sorted(large[i])
        for v in variants:
            jobs.append((large[i][v], os.path.join(GALLERY, 'card', f'{i}{v}.jpg'), 'card'))
            face = faces.get((i, v)) or faces.get((i, 'a'))
            if face:
                jobs.append((face, os.path.join(GALLERY, 'thumb', f'{i}{v}.jpg'), 'thumb'))
        g = groups.setdefault(c['card_character_id'], {'id': c['card_character_id'], 'name': chars.get(c['card_character_id'], '?'), 'cards': []})
        g['cards'].append({'id': i, 'name': c['name'], 'rarity': c['rarity'], 'variants': variants})
    for i in memories:
        jobs.append((f'memorycardlarge_{i}.png', os.path.join(GALLERY, 'memory', f'{i}.jpg'), 'memory'))
        if f'memorycardface_{i}.png' in names:
            jobs.append((f'memorycardface_{i}.png', os.path.join(GALLERY, 'thumb', f'm{i}.jpg'), 'thumb'))

    todo = [j for j in jobs if not os.path.exists(j[1])]
    print(f'-- {len(jobs)} pictures, {len(todo)} to extract ({len(ids)} cards, {len(memories)} memory cards, {len(bgs)} home backgrounds)', flush=True)
    errors = []
    with ProcessPoolExecutor(a.workers) as ex:
        for out, err in ex.map(job, todo, chunksize=4):
            if err:
                errors.append((os.path.relpath(out, PUBLIC), err))
    for e in errors:
        print('   failed', *e)

    # 4. unreleased cards from the official card gallery (archive/external/card_gallery_unreleased/)
    unrel_manifest = os.path.join(UNRELEASED_DIR, 'manifest.json')
    n_unrel = 0
    if os.path.exists(unrel_manifest):
        from PIL import Image
        entries = json.load(open(unrel_manifest, encoding='utf-8'))
        if a.limit:
            entries = entries[:a.limit]
        for m in entries:
            cid = m['id']
            variants = []
            cx, cy, side = m['crop']
            for v, key in (('a', 'before'), ('b', 'after')):
                src = os.path.join(UNRELEASED_DIR, m[key])
                if not os.path.exists(src):
                    continue
                card_out = os.path.join(GALLERY, 'card', f'{cid}{v}.jpg')
                if not os.path.exists(card_out):
                    shutil.copy2(src, card_out)
                thumb_out = os.path.join(GALLERY, 'thumb', f'{cid}{v}.jpg')
                if not os.path.exists(thumb_out):
                    with Image.open(src) as im:
                        crop = im.crop((cx, cy, cx + side, cy + side))
                        save_jpeg(crop, thumb_out, size=200)
                variants.append(v)
            if variants:
                g = groups.setdefault(m['char_id'], {'id': m['char_id'], 'name': m['char_name'], 'cards': []})
                g['cards'].append({'id': cid, 'name': m['name'], 'rarity': None, 'variants': variants, 'unreleased': True})
                n_unrel += 1

    ok = lambda p: os.path.exists(os.path.join(GALLERY, p))
    for g in groups.values():
        for c in g['cards']:
            c['variants'] = [v for v in c['variants'] if ok(f'card/{c["id"]}{v}.jpg')]
        g['cards'] = [c for c in g['cards'] if c['variants']]
    gallery = {
        'characters': sorted((g for g in groups.values() if g['cards']), key=lambda g: g['id']),
        'memory': [{'id': i, 'rarity': support.get(i, {}).get('rarity')} for i in memories if ok(f'memory/{i}.jpg')],
    }
    json.dump(gallery, open(os.path.join(PUBLIC, 'data', 'gallery.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    bgs = [b for b in bgs if os.path.exists(os.path.join(PUBLIC, 'bg', b['bg'] + '.png'))]
    json.dump(bgs, open(os.path.join(PUBLIC, 'data', 'home_bgs.json'), 'w', encoding='utf-8'), indent=0)
    n = sum(len(g['cards']) for g in gallery['characters'])
    print(f'-- gallery.json: {len(gallery["characters"])} characters, {n} cards ({n_unrel} unreleased), {len(gallery["memory"])} memory cards; '
          f'home_bgs.json: {len(bgs)}; {len(errors)} failed', flush=True)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
