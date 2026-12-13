"""Extract Live2D characters for the viewer.

For each character id used by the given scenario files (ScenarioData.character,
e.g. "subaru01"), copies ac_<id>.prefab and its ac_<id>_*.anim motion bundles to
a scratch folder, runs UnityLive2DExtractor on it (moc3 + textures + motions
converted to motion3.json), and moves the result to <out>/<id>/ with the model
file renamed to <id>.model3.json.

usage: extract_live2d.py <assets_dir> <out_dir> <scenario.json>...
       extract_live2d.py <assets_dir> <out_dir> --ids <id>...   (outfit candidates for detect_cards)
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools', 'l2dex', 'UnityLive2DExtractor.exe')


def characters(paths):
    ids = set()
    for p in paths:
        for x in json.load(open(p, encoding='utf-8')):
            ids.update(c.strip() for c in x.get('character', '').split('\n') if c.strip())
    return sorted(ids)


def extract(assets, out, cid):
    prefab = os.path.join(assets, f'ac_{cid}.prefab')
    if not os.path.exists(prefab):
        return 'no prefab'
    dst = os.path.join(out, cid)
    if os.path.exists(os.path.join(dst, f'{cid}.model3.json')):
        return 'cached'
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, 'in')
        os.makedirs(src)
        shutil.copy2(prefab, src)
        for a in glob.glob(os.path.join(assets, f'ac_{cid}_*.anim')):
            shutil.copy2(a, src)
        try:
            subprocess.run([TOOL, src], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:      # ajin01 hangs the extractor (2026-11-18); a model takes ~1 s
            return 'extractor timed out'
        models = glob.glob(os.path.join(tmp, 'Live2DOutput', '**', '*.model3.json'), recursive=True)
        if not models:
            return 'extractor produced nothing'
        mdir = os.path.dirname(models[0])
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(mdir, dst)
    old = glob.glob(os.path.join(dst, '*.model3.json'))[0]
    model = json.load(open(old, encoding='utf-8'))
    moc = model['FileReferences']['Moc']
    os.rename(os.path.join(dst, moc), os.path.join(dst, f'{cid}.moc3'))
    model['FileReferences']['Moc'] = f'{cid}.moc3'
    # index motions by name so the viewer can look up "AC_subaru01_act_unazuku"
    model['FileReferences']['Motions'] = {
        os.path.basename(m['File']).replace('.motion3.json', '').lower(): [m]
        for group in model['FileReferences']['Motions'].values() for m in group}
    os.remove(old)
    json.dump(model, open(os.path.join(dst, f'{cid}.model3.json'), 'w', encoding='utf-8'), indent=1)
    return f"{len(model['FileReferences']['Motions'])} motions"


def main():
    assets, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    ids = sys.argv[4:] if sys.argv[3] == '--ids' else characters(sys.argv[3:])
    for cid in ids:
        print(cid, extract(assets, out, cid), flush=True)
    # every extracted model with its motions, for the viewer's outfit/motion detection
    index = {os.path.basename(os.path.dirname(m)): sorted(json.load(open(m, encoding='utf-8'))['FileReferences']['Motions'])
             for m in glob.glob(os.path.join(out, '*', '*.model3.json'))}
    json.dump(index, open(os.path.join(out, 'index.json'), 'w', encoding='utf-8'), indent=0)


if __name__ == '__main__':
    main()
