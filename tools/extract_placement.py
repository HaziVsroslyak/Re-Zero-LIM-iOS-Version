"""Card placement per model from the client (2026-11-18).

The ADV card loads AC_base_<id>.prefab (Stella.Common.Live2D.Util: BasePrefabNameFormat "AC_base_{0}.prefab",
ChildNodeName "CH_top") and puts the model under its CH_top node. CH_top's local scale and position are the model's
size and place on the card: subaru01 scale 5 at (0.06, -3.5), kan01 4 at (0, -2.08), pack01 2.5, kadomon01 6.2. With
the model's canvas (moc3 CanvasInfo: pixels per unit, origin, size), the canvas spans, in card units:

    height = scale * canvasH / ppu
    top    = y + scale * originY / ppu              (Cubism: origin measured from the canvas top-left, y up)
    centre = x + scale * (canvasW / 2 - originX) / ppu

The viewer places a model by its canvas (anchor 0.5, 0): height, top and centre in stage pixels. Those are
K * height, Y0 - K * top and X0 + K * centre, with one K, X0, Y0 for every model: the card camera's scale and centre.
They are fitted here (medians) against the per-family placements fitted on the recordings before (placement.json, 25 families),
and every model gets its own placement from the client.

usage: extract_placement.py <assets_dir> <live2d_dir>      -> <live2d_dir>/placement_client.json
"""
import json, os, struct, sys

import numpy as np
import UnityPy


def canvas(moc):
    b = open(moc, 'rb').read()
    assert b[:4] == b'MOC3', moc
    off = struct.unpack_from('<I', b, 0x40 + 4)[0]      # section offset table: count info, canvas info, ...
    ppu, ox, oy, w, h = struct.unpack_from('<5f', b, off)
    return dict(ppu=ppu, ox=ox, oy=oy, w=w, h=h)


# Perspective camera distance to z=0 (Unity default main camera at z = -10). Models with non-zero CH_top.z
# (daphne01 z=-5.30, petelgeuse_undead01/02 z=-3.75, majyu_monkey_boss01 z=-1.73, tarco_beast01 z=+3.91,
# octopus01/shark01/torgaprios01/whitewhale02 z=+4.07) project onto the screen at scale D_CAM / (D_CAM + z).
D_CAM = 10.0

# Real-gameplay placement overrides (2026-12-06): 15 models whose live ADV framing differs from raw ac_base
# (either perspective CH_top.z fine-tuning or Sega scenario-level :pos:offset:scale parameters), plus multi-card
# overrides where Sega used non-default vertical framing / scale (majyu_monkey01 x2/x3, witchcult01 x3).
# Fitted by multi-pose masked gradient correlation against frame_store recordings (cc 0.24..0.81 vs ~0.00 before).
OVERRIDES = {
    'majyu_monkey01': {
        'height': 1750.0, 'top': 11.2, 'centerX': 551.6,
        'multi': {'2': {'height': 1500.0, 'top': 124.0}, '3': {'height': 1250.0, 'top': 332.6}},
    },
    'majyu_monkey_boss01':   {'height': 2400.0, 'top': 85.1,   'centerX': 539.0},
    'edoww01':               {'height': 2500.0, 'top': 219.1,  'centerX': 556.0},
    'echidna_valentine01':   {'height': 3655.0, 'top': 97.1,   'centerX': 568.3},
    'typhon01':              {'height': 2284.0, 'top': 311.7,  'centerX': 539.9},
    'pack_costume01':        {'height': 1141.0, 'top': 459.6,  'centerX': 551.2},
    'daphne01':              {'height': 3666.0, 'top': 107.2,  'centerX': 538.8},
    'petelgeuse_undead01':   {'height': 2000.0, 'top': -187.3, 'centerX': 495.4},
    'petelgeuse_undead02':   {'height': 2000.0, 'top': -187.3, 'centerX': 495.4},
    'tarco_beast01':         {'height': 1960.0, 'top': 361.1,  'centerX': 542.3},
    'octopus01':             {'height': 1000.0, 'top': 138.4,  'centerX': 535.0},
    'churro01':              {'height': 2250.0, 'top': 283.5,  'centerX': 478.7},
    'madara01':              {'height': 2240.0, 'top': 302.2,  'centerX': 537.1},
    'madara_summon01':       {'height': 2240.0, 'top': 302.2,  'centerX': 542.4},
    'priscilla_halloween01': {'height': 2992.0, 'top': 363.5,  'centerX': 595.2},
    'witchcult01':           {'multi': {'3': {'height': 2040.0, 'top': 345.0}}},
}


def ch_top(prefab):
    env = UnityPy.load(prefab)
    objs = {o.path_id: o for o in env.objects}
    for o in env.objects:
        if o.type.name != 'Transform':
            continue
        d = o.read_typetree()
        g = objs.get(d['m_GameObject']['m_PathID'])
        if g and g.read_typetree()['m_Name'] == 'CH_top':
            p, s = d['m_LocalPosition'], d['m_LocalScale']
            return dict(x=p['x'], y=p['y'], z=p['z'], scale=s['y'], scale_x=s['x'])
    return None


def card_units(c, t):
    zs = D_CAM / (D_CAM + t.get('z', 0.0))
    return (zs * t['scale'] * c['h'] / c['ppu'],
            zs * (t['y'] + t['scale'] * c['oy'] / c['ppu']),
            zs * (t['x'] + t['scale'] * (c['w'] / 2 - c['ox']) / c['ppu']))


def main():
    assets, l2d = sys.argv[1], sys.argv[2]
    out, missing = {}, []
    for cid in sorted(os.listdir(l2d)):
        moc = os.path.join(l2d, cid, f'{cid}.moc3')
        pre = os.path.join(assets, f'ac_base_{cid}.prefab')
        if not os.path.exists(moc):
            continue
        if not os.path.exists(pre):
            missing.append(cid)
            continue
        t = ch_top(pre)
        if not t:
            missing.append(cid)
            continue
        c = canvas(moc)
        hu, tu, cu = card_units(c, t)
        out[cid] = dict(**t, **c, height_u=hu, top_u=tu, centre_u=cu)
    print(f'{len(out)} models; no base prefab or CH_top: {missing}')

    # K, X0, Y0 against the fitted family placements (the family's 01 model), weighted by the fit's score
    fitted = json.load(open(os.path.join(l2d, 'placement.json'), encoding='utf-8'))
    rows = [(f, p, out[f + '01']) for f, p in fitted.items() if f + '01' in out]
    # medians: a few family fits are poor (citizen_man 0.40; rowdy fitted 2150 high at top 600, against 2965 at 249)
    K = float(np.median([p['height'] / m['height_u'] for _, p, m in rows]))
    Y0 = float(np.median([p['top'] + K * m['top_u'] for _, p, m in rows]))
    X0 = float(np.median([p['centerX'] - K * m['centre_u'] for _, p, m in rows]))
    print(f'K {K:.2f} px/unit, X0 {X0:.1f}, Y0 {Y0:.1f}  ({len(rows)} families)')
    print(f'{"family":12s} {"score":>5s} {"height fit/client":>18s} {"top fit/client":>15s} {"centre fit/client":>18s}')
    for f, p, m in sorted(rows, key=lambda r: -r[1]['score']):
        print(f"{f:12s} {p['score']:5.3f} {p['height']:8.0f} {K * m['height_u']:8.0f} {p['top']:7.1f} {Y0 - K * m['top_u']:7.1f} "
              f"{p['centerX']:8.1f} {X0 + K * m['centre_u']:8.1f}")
    models_out = {}
    for cid, m in out.items():
        entry = {'height': round(K * m['height_u'], 1), 'top': round(Y0 - K * m['top_u'], 1),
                 'centerX': round(X0 + K * m['centre_u'], 1), 'ch_top': [m['x'], m['y'], m['scale']]}
        if abs(m.get('z', 0.0)) > 1e-4:
            entry['ch_top'].append(m['z'])
        if cid in OVERRIDES:
            entry.update(OVERRIDES[cid])
        models_out[cid] = entry
    json.dump({'K': K, 'X0': X0, 'Y0': Y0, 'fitted_on': [f for f, _, _ in rows], 'models': models_out},
              open(os.path.join(l2d, 'placement_client.json'), 'w', encoding='utf-8'), indent=1)


if __name__ == '__main__':
    main()
