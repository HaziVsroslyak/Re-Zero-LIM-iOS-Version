"""Decode Unity UI AnimationClips (muscle clips) from the APK into sampled curves.

Clips are stored as m_MuscleClip: streamed Hermite keys, dense samples and
constants, bound by CRC32(path) / CRC32(property) in m_ClipBindingConstant.
Paths are resolved against every sub-path of the dumped prefabs; properties
against the usual UI property names.

Output: <out>/<clip>.json = {duration, fps, curves: [{path, type, attr, values[]}]}
usage: extract_ui_anims.py <apk_data_dir> <out_dir> <clip name>...
"""
import binascii, glob, json, os, struct, sys
import UnityPy

EXTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'extract')
FPS = 60
TYPES = {1: 'GameObject', 4: 'Transform', 114: 'MonoBehaviour', 224: 'RectTransform', 225: 'CanvasGroup'}
PROPS = ['m_Alpha', 'm_IsActive', 'm_Enabled', 'm_FillAmount', 'm_fontSize', 'm_characterSpacing', 'm_wordSpacing',
         'm_lineSpacing', 'm_fontSizeBase', 'mQuakePower', 'mQuakeSpeed', 'power', 'speed', 'm_UVRect.x', 'm_UVRect.y',
         'QuakeParam', 'QuakeParamSub', 'TouchParam']  # CardQuakeController / CardBehaviour (CardQuake_* clips)
for base in ('m_LocalScale', 'm_LocalPosition', 'm_AnchoredPosition', 'm_SizeDelta', 'm_AnchorMin', 'm_AnchorMax',
             'm_Pivot', 'localEulerAnglesRaw', 'm_LocalEulerAnglesHint', 'm_Color', 'm_LocalRotation', 'm_fontColor',
             'm_faceColor', 'm_UVRect'):
    for s in ('.x', '.y', '.z', '.w', '.r', '.g', '.b', '.a'):
        PROPS.append(base + s)
ATTR = {binascii.crc32(p.encode()): p for p in PROPS}
TRANSFORM_ATTR = {1: ('m_LocalPosition', 3), 2: ('m_LocalRotation', 4), 3: ('m_LocalScale', 3), 4: ('localEulerAnglesRaw', 3)}


def path_hashes():
    """CRC32 of every node path relative to every ancestor (Animator paths are relative)."""
    out = {0: ''}

    def rec(n, stack):
        for i in range(len(stack) + 1):
            rel = '/'.join([x['name'] for x in stack[i:]] + [n['name']])
            out[binascii.crc32(rel.encode())] = rel
        for c in n['children']:
            rec(c, stack + [n])
    for p in glob.glob(os.path.join(EXTRACT, 'prefabs', '*.json')):
        rec(json.load(open(p, encoding='utf-8')), [])
    return out


def curve_layout(bindings):
    """Expand bindings to curve slots: Transform vectors take 3-4 slots."""
    slots = []
    for b in bindings:
        if b['typeID'] == 4 and b['attribute'] in TRANSFORM_ATTR:
            name, n = TRANSFORM_ATTR[b['attribute']]
            for k in range(n):
                slots.append((b, f'{name}.{"xyzw"[k]}'))
        else:
            slots.append((b, ATTR.get(b['attribute'], f'#{b["attribute"]}')))
    return slots


def streamed(data):
    """StreamedClip: frames of (time, nkeys, nkeys x (index, coeff[4]))."""
    buf = struct.pack(f'<{len(data)}I', *data)
    frames, p = [], 0
    while p < len(buf):
        t, n = struct.unpack_from('<fi', buf, p); p += 8
        keys = []
        for _ in range(n):
            i, a, b, c, d = struct.unpack_from('<i4f', buf, p); p += 20
            keys.append((i, (a, b, c, d)))
        frames.append((t, keys))
    return frames


def decode(tt, hashes):
    mc = tt['m_MuscleClip']['m_Clip']['data']
    dur = tt['m_MuscleClip']['m_StopTime']
    slots = curve_layout(tt['m_ClipBindingConstant']['genericBindings'])
    n_samples = max(1, int(round(dur * FPS)) + 1)
    values = {}
    # streamed: each key holds a cubic valid from its time until the curve's next key
    sc = mc['m_StreamedClip']
    if sc['curveCount']:
        keys = {}
        for t, ks in streamed(sc['data']):
            for i, coeff in ks:
                keys.setdefault(i, []).append((t, coeff))
        for i, ks in keys.items():
            ks = [k for k in ks if abs(k[0]) < 1e6]
            arr = []
            ks.sort(key=lambda k: k[0])
            for s in range(n_samples):
                t = s / FPS
                if t < ks[0][0]:                       # before the first key: hold its value
                    arr.append(ks[0][1][3])
                    continue
                k = ks[0]
                for kk in ks:
                    if kk[0] <= t + 1e-6:
                        k = kk
                dt = t - k[0]
                a, b, c, d = k[1]
                arr.append(((a * dt + b) * dt + c) * dt + d)
            values[i] = arr
    dc = mc['m_DenseClip']
    off = sc['curveCount']
    if dc['m_CurveCount']:
        cnt, fc, sr, bt, sa = dc['m_CurveCount'], dc['m_FrameCount'], dc['m_SampleRate'], dc['m_BeginTime'], dc['m_SampleArray']
        for c in range(cnt):
            arr = []
            for s in range(n_samples):
                f = min(fc - 1, max(0, int(round((s / FPS - bt) * sr))))
                arr.append(sa[f * cnt + c])
            values[off + c] = arr
    off += dc['m_CurveCount']
    for c, v in enumerate(mc['m_ConstantClip']['data']):
        values[off + c] = [v] * n_samples
    curves = []
    for i, arr in sorted(values.items()):
        if i >= len(slots):
            continue
        b, attr = slots[i]
        curves.append({'path': hashes.get(b['path'], f'#{b["path"]}'), 'type': TYPES.get(b['typeID'], b['typeID']),
                       'attr': attr, 'values': [round(v, 4) for v in arr]})
    return {'duration': dur, 'fps': FPS, 'loop': tt['m_MuscleClip'].get('m_LoopTime', False) or tt['m_WrapMode'] == 2,
            'curves': curves}


def main():
    data_dir, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    idx = json.load(open(os.path.join(EXTRACT, 'apk_index.json'), encoding='utf-8'))
    hashes = path_hashes()
    want = set(sys.argv[3:])
    envs = {}
    for f, pid, t, n in idx:
        if t != 'AnimationClip' or n not in want:
            continue
        env = envs.setdefault(f, UnityPy.load(os.path.join(data_dir, f)))
        o = next(o for o in env.objects if o.path_id == pid)
        res = decode(o.read_typetree(), hashes)
        json.dump(res, open(os.path.join(out, n + '.json'), 'w'), separators=(',', ':'))
        print(n, f"{res['duration']:.2f}s", ', '.join(f"{c['path'] or '.'}:{c['attr']}" for c in res['curves'])[:200])
        want.discard(n)
    if want:
        print('not found:', sorted(want))


if __name__ == '__main__':
    main()
