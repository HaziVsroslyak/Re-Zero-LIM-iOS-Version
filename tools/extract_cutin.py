"""Item cut-in (playfx,adv_cutin_item<NNN>): the item pictures and the cut-in prefab's animation, for viewer/src/commands.js.

  <out>/adv_cutin_itemNNN.png   the 1024x1024 item pictures (frame included)
  <out>/adv_cutin_item.json     {clips: {ADV_cutin_in|ADV_cutin_out: {length, x: [[t, a, b, c, d]...]}}, quad: scale of the Quad}

The prefab (adv_cutin_item.prefab) animates the position of its `move` object with two clips whose generic data is a streamed clip:
frames of (time, then per curve its cubic coefficients), value = a dt^3 + b dt^2 + c dt + d with dt since the frame's time (x, y, z).
The Quad's picture is set at runtime by the client; the unit is world units (the viewer's scale is fitted, see commands.js).

usage: extract_cutin.py <assets_dir> <out_dir>
"""
import glob, json, os, struct, sys
import UnityPy


def streamed(sd, n):
    """[(time, [(a, b, c, d) per curve])] from a StreamedClip's words (the first frame is time -inf: initial values)."""
    b = struct.pack('<%dI' % len(sd), *sd)
    i, frames = 0, []
    while i + 8 <= len(b):
        tm, cnt = struct.unpack_from('<fI', b, i)
        i += 8
        keys = {}
        for _ in range(cnt):
            idx, = struct.unpack_from('<I', b, i)
            keys[idx] = struct.unpack_from('<4f', b, i + 4)
            i += 20
        if tm == float('inf'):
            break
        frames.append((tm, [keys.get(k, (0, 0, 0, 0)) for k in range(n)]))
    return frames


def main():
    assets, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    for p in sorted(glob.glob(os.path.join(assets, 'adv_cutin_item*.png'))):
        for o in UnityPy.load(p).objects:
            if o.type.name == 'Texture2D':
                t = o.read()
                t.image.save(os.path.join(out, t.m_Name.lower() + '.png'))
    env = UnityPy.load(os.path.join(assets, 'adv_cutin_item.prefab'))
    res = {'clips': {}}
    for o in env.objects:
        if o.type.name == 'AnimationClip':
            t = o.read_typetree()
            cl = t['m_MuscleClip']['m_Clip']['data']['m_StreamedClip']
            fr = [f for f in streamed(cl['data'], cl['curveCount']) if f[0] > -1e30]
            res['clips'][t['m_Name']] = {'length': t['m_MuscleClip']['m_StopTime'], 'x': [[tm, *c[0]] for tm, c in fr],
                                         'y': [[tm, *c[1]] for tm, c in fr], 'z': [[tm, *c[2]] for tm, c in fr]}
    for o in env.objects:
        if o.type.name == 'GameObject' and o.read_typetree()['m_Name'] == 'Quad':
            for c in o.read_typetree()['m_Component']:
                tf = next((x for x in env.objects if x.path_id == c['component']['m_PathID'] and x.type.name == 'Transform'), None)
                if tf:
                    res['quad'] = [tf.read_typetree()['m_LocalScale'][k] for k in 'xyz']
    json.dump(res, open(os.path.join(out, 'adv_cutin_item.json'), 'w'), indent=1)
    print(len(glob.glob(os.path.join(out, 'adv_cutin_item*.png'))), 'pictures;', {k: v['length'] for k, v in res['clips'].items()}, 'quad', res.get('quad'))


if __name__ == '__main__':
    main()
