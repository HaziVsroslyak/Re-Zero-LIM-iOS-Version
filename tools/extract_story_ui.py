"""The story select screens' pictures and the scene chart's grid, from the client (docs/notes/story-select-redesign.md):

  1. the chapter pictures ADV_CH_{id:00}.png (Stella.Scenes.ADVSelect.Cell.View: the diamond's thumbnail, 360 x 360) as
     viewer/public/ui/story/ch/<id>.jpg
  2. the scene thumbnails adv_sc_{scene_id:d8}.png (SceneIcon.LoadThumbnail, 400 x 160; the section cell shows its root
     scene's) as viewer/public/ui/story/sc/<scene_id>.jpg, for every scene of the index that has one
  3. viewer/public/data/scene_chart.json: sections: per section, per scene id [pos_x, pos_y, is_root, is_end, route_type]
     from the master data's AdventureScene (SceneNode: x = 320 pos_x, y = -240 pos_y); thumbs / chapters: the ids
     with a picture; scripted: per section, the scene numbers its script has lines in

A re-run extracts only what is missing.

usage: extract_story_ui.py
"""
import glob, json, os

import UnityPy

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
ASSETS = os.path.join(ROOT, 'archive', 'files', 'AssetBundle', 'assets')
PUB = os.path.join(ROOT, 'viewer', 'public')
OUT = os.path.join(PUB, 'ui', 'story')
MASTER = os.path.join(ROOT, 'archive', 'server', 'common_GetBaseData', 'type=Adv,key=0.decoded.json')


def texture(path):
    for o in UnityPy.load(path).objects:
        if o.type.name == 'Texture2D':
            return o.read().image
    return None


def save(img, dst, quality=88):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    img.convert('RGB').save(dst, quality=quality)


def main():
    index = json.load(open(os.path.join(PUB, 'data', 'index.json'), encoding='utf-8'))
    n = 0
    for p in sorted(glob.glob(os.path.join(ASSETS, 'adv_ch_*.png'))):
        cid = int(os.path.basename(p)[7:9])
        dst = os.path.join(OUT, 'ch', f'{cid}.jpg')
        if not os.path.exists(dst):
            save(texture(p), dst, 90)
            n += 1
    print(f'chapter pictures: {n} written')

    ids = [x['id'] for c in index for s in c['sections'] for x in s.get('scenes', []) if x.get('id')]
    n = missing = 0
    for sid in ids:
        dst = os.path.join(OUT, 'sc', f'{sid}.jpg')
        if os.path.exists(dst):
            continue
        src = os.path.join(ASSETS, f'adv_sc_{sid:08d}.png')
        if not os.path.exists(src):
            missing += 1
            continue
        img = texture(src)
        if img is None:
            missing += 1
            continue
        save(img, dst)
        n += 1
    have = len(glob.glob(os.path.join(OUT, 'sc', '*.jpg')))
    print(f'scene thumbnails: {n} written, {have} in all, {missing} scenes have none in the bundles')

    base = json.load(open(MASTER, encoding='utf-8'))
    chart = {}
    for s in base['AdventureScene']:
        chart[s['section_id']] = {x['id']: [x['pos_x'], x['pos_y'], x['is_root'], x['is_end'], x.get('route_type', 0)]
                                  for x in s['scene_list']}
    thumbs = sorted(int(os.path.basename(p)[:-4]) for p in glob.glob(os.path.join(OUT, 'sc', '*.jpg')))
    chapters = sorted(int(os.path.basename(p)[:-4]) for p in glob.glob(os.path.join(OUT, 'ch', '*.jpg')))
    # the scenes each section's script has lines in (a section is Complete once all of them are seen; 1001's scene 20, the
    # anime opening, has none)
    scripted = {}
    for c in index:
        for sec in c['sections']:
            f = os.path.join(PUB, 'data', 'scenario', sec.get('file') or '')
            if not sec.get('file') or not os.path.exists(f):
                continue
            nums = {x.get('_src', {}).get('scene') for x in json.load(open(f, encoding='utf-8'))}
            scripted[sec['id']] = sorted(n for n in nums if n is not None)
    out = {'sections': chart, 'thumbs': thumbs, 'chapters': chapters, 'scripted': scripted}
    json.dump(out, open(os.path.join(PUB, 'data', 'scene_chart.json'), 'w', encoding='utf-8'), separators=(',', ':'))
    print(f'scene_chart.json: {len(chart)} sections, {sum(len(v) for v in chart.values())} scenes, {len(thumbs)} thumbnails')


if __name__ == '__main__':
    main()
