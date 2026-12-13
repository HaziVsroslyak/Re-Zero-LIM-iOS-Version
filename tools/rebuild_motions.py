"""Rebuild the viewer's motion3.json files from the game's AnimationClips (2026-11-17, renderer fidelity).

UnityLive2DExtractor wrote each curve as straight lines between its keys. The game's clips are Mecanim streamed clips:
every key carries a cubic polynomial (value = a dt^3 + b dt^2 + c dt + d from the key's time) that the Animator
evaluates, and the act clips' keys have flat tangents, so every move eases in and out. The straight lines were off by
up to 9.6% of each curve's range (the largest gap between an ease and a line), mid-gesture.

Here every curve is rebuilt from the clip itself:
  streamed  each key's cubic segment as a Bezier segment with its control points at the time thirds (exact: with
            AreBeziersRestricted the curve parameter is the time share, so a Bezier holds any cubic in time)
  dense     a linear segment between consecutive samples (Unity interpolates dense clips linearly)
  constant  one value held over the clip
Bindings are matched to parameter / part ids by Unity's path hash: CRC32 of 'Parameters/<id>' or 'Parts/<id>', ids
taken from the model's existing motion files. Meta (Fps, Loop, UserData) is kept from the existing file; Duration is
the clip's stop - start time.

Every rebuilt curve is checked against the clip's own evaluation at 1/120 s steps; a file whose error exceeds 1e-3 of
the curve's range is not written.

usage: rebuild_motions.py <assets_dir> <live2d_dir> [model_id ...] [--backup <dir>] [--dry]
"""
import glob, json, os, shutil, struct, sys, zlib

import UnityPy


def streamed_curves(clip):
    """{curve index: [(time, a, b, c, d), ...]} from a streamed clip (frames: time f32, count u32, keys of index i32 and
    four f32 coefficients). The first frame sits at -FLT_MAX."""
    sc = clip['m_StreamedClip']
    words = sc.get('data', [])
    raw = struct.pack(f'<{len(words)}I', *words)
    out = {i: [] for i in range(sc.get('curveCount', 0))}
    p = 0
    while p < len(raw):
        time, n = struct.unpack_from('<fI', raw, p)
        p += 8
        for _ in range(n):
            idx, a, b, c, d = struct.unpack_from('<i4f', raw, p)
            p += 20
            out.setdefault(idx, []).append((time, a, b, c, d))
    return out


def poly(k, x):
    tm, a, b, c, d = k
    if tm < -1e30:
        return d
    dt = x - tm
    return ((a * dt + b) * dt + c) * dt + d


def ev_streamed(keys, x):
    k = keys[0]
    for q in keys:
        if q[0] <= x + 1e-9:
            k = q
        else:
            break
    return poly(k, x)


def segments_streamed(keys, dur):
    """Motion3 segments from a streamed curve's keys over [0, dur]."""
    real = [k for k in keys if k[0] > -1e30]
    if not real:
        v = keys[0][4] if keys else 0.0
        return [0.0, v, 0, dur, v]
    first = real[0]
    v0 = poly(keys[0], 0.0) if first[0] > 0 else poly(first, 0.0)
    segs = [0.0, v0]
    if first[0] > 1e-6:                          # before the first real key: the -FLT_MAX key's constant
        segs += [0, first[0], v0]
    for k, nxt in zip(real, real[1:] + [None]):
        t0 = max(0.0, k[0])
        t1 = min(dur, nxt[0]) if nxt else dur
        if t1 <= t0 + 1e-7:
            continue
        h = t1 - t0
        _, a, b, c, d = k
        p0, p3 = poly(k, t0), poly(k, t1)
        if abs(a) < 1e-9 and abs(b) < 1e-9:
            segs += [0, t1, p3]
        else:
            # derivatives at the ends (dt from the key's own time, which may precede t0 only for the clamp at 0)
            dt0, dt1 = t0 - k[0], t1 - k[0]
            s0 = (3 * a * dt0 + 2 * b) * dt0 + c
            s1 = (3 * a * dt1 + 2 * b) * dt1 + c
            segs += [1, t0 + h / 3, p0 + s0 * h / 3, t0 + 2 * h / 3, p3 - s1 * h / 3, t1, p3]
    if segs[-2] < dur - 1e-6:
        segs += [0, dur, segs[-1]]
    return segs


def ev_segments(s, x):
    t, v, i = s[0], s[1], 2
    if x <= t:
        return v
    while i < len(s):
        typ = s[i]
        if typ == 1:
            c1, c2, t1, v1 = s[i + 2], s[i + 4], s[i + 5], s[i + 6]
            if x <= t1:
                r = (x - t) / ((t1 - t) or 1)
                u = 1 - r
                return u * u * u * v + 3 * u * u * r * c1 + 3 * u * r * r * c2 + r * r * r * v1
            t, v, i = t1, v1, i + 7
        else:
            t1, v1 = s[i + 1], s[i + 2]
            if x <= t1:
                if typ == 0:
                    return v + (v1 - v) * (x - t) / ((t1 - t) or 1)
                return v if typ == 2 else v1
            t, v, i = t1, v1, i + 3
    return v


def rebuild(anim_path, old):
    """(new motion3 dict, stats) or (None, reason)."""
    env = UnityPy.load(anim_path)
    o = next((o for o in env.objects if o.type.name == 'AnimationClip'), None)
    if o is None:
        return None, 'no clip'
    t = o.read_typetree()
    mc = t['m_MuscleClip']
    clip = mc['m_Clip'].get('data', mc['m_Clip'])
    dur = round(mc['m_StopTime'] - mc['m_StartTime'], 6)
    stream = streamed_curves(clip)
    ns = len(stream)
    dc = clip['m_DenseClip']
    nd, nfr, rate, begin = dc.get('m_CurveCount', 0), dc.get('m_FrameCount', 0), dc.get('m_SampleRate', 30) or 30, dc.get('m_BeginTime', 0)
    dense = dc.get('m_SampleArray', [])
    const = clip['m_ConstantClip'].get('data', [])
    binds = t['m_ClipBindingConstant']['genericBindings']
    ids = {}
    for c in old['Curves']:
        pre = 'Parameters/' if c['Target'] == 'Parameter' else 'Parts/'
        ids[zlib.crc32((pre + c['Id']).encode())] = (c['Target'], c['Id'])
    for extra in old.get('_ids', []):
        ids.setdefault(zlib.crc32(('Parameters/' + extra).encode()), ('Parameter', extra))
    curves, worst, unmatched = [], 0.0, 0
    total = ns + nd + len(const)
    for i in range(total):
        if i >= len(binds):
            unmatched += 1
            continue
        key = ids.get(binds[i]['path'])
        if key is None:
            unmatched += 1
            continue
        if i < ns:
            segs = segments_streamed(stream[i], dur)
            truth = lambda x, k=stream[i]: ev_streamed(k, x)
        elif i < ns + nd:
            j = i - ns
            vals = [dense[f * nd + j] for f in range(nfr)]
            times = [begin + f / rate for f in range(nfr)]
            segs = [times[0], vals[0]]
            for tt, vv in zip(times[1:], vals[1:]):
                segs += [0, tt, vv]
            if times[0] > 0:
                segs = [0.0, vals[0], 0, times[0], vals[0]] + segs[2:]
            if times[-1] < dur - 1e-6:
                segs += [0, dur, vals[-1]]
            truth = None
        else:
            v = const[i - ns - nd]
            segs = [0.0, v, 0, dur, v]
            truth = None
        if truth:
            vals = [truth(k / 120) for k in range(int(dur * 120) + 1)]
            rng = max(1e-6, max(vals) - min(vals))
            err = max(abs(truth(k / 120) - ev_segments(segs, k / 120)) for k in range(int(dur * 120) + 1))
            worst = max(worst, err / rng if rng > 1e-6 else err)
        curves.append({'Target': key[0], 'Id': key[1], 'Segments': [round(x, 6) for x in segs]})
    if worst > 1e-3:
        return None, f'check failed: error {worst:.2e} of range'
    # nothing the old file animated may go missing: a curve this reader cannot name (the model's own opacity,
    # Target 'Model') is carried over from the old file as it was
    have = {(c['Target'], c['Id']) for c in curves}
    kept = [c for c in old['Curves'] if (c['Target'], c['Id']) not in have]
    if any(c['Target'] != 'Model' for c in kept):
        return None, f"would drop {[(c['Target'], c['Id']) for c in kept][:3]}"
    curves += kept
    nseg = sum(sum(1 for _ in iter_segments(c['Segments'])) for c in curves)
    npts = sum(1 + sum(3 if s == 1 else 1 for s in iter_segments(c['Segments'])) for c in curves)
    meta = dict(old['Meta'])
    meta.update({'Duration': dur, 'CurveCount': len(curves), 'TotalSegmentCount': nseg, 'TotalPointCount': npts,
                 'AreBeziersRestricted': True})
    new = {k: v for k, v in old.items() if not k.startswith('_')}
    new['Meta'] = meta
    new['Curves'] = curves
    return new, {'curves': len(curves), 'streamed': ns, 'dense': nd, 'constant': len(const), 'unmatched': unmatched, 'err': worst}


def iter_segments(s):
    i = 2
    while i < len(s):
        yield s[i]
        i += 7 if s[i] == 1 else 3


def main():
    args = sys.argv[1:]
    dry = '--dry' in args
    backup = args[args.index('--backup') + 1] if '--backup' in args else None
    pos = [a for i, a in enumerate(args) if not a.startswith('--') and (i == 0 or args[i - 1] != '--backup')]
    assets, live2d, only = pos[0], pos[1], set(pos[2:])
    models = sorted(d for d in os.listdir(live2d) if os.path.isdir(os.path.join(live2d, d, 'motions')))
    if only:
        models = [m for m in models if m in only]
    stats = {'written': 0, 'failed': 0, 'no anim': 0}
    fails = []
    for mid in models:
        files = sorted(glob.glob(os.path.join(live2d, mid, 'motions', '*.motion3.json')))
        # every id the model's motions animate, so a clip binding to an id its old file lacked still resolves
        allids = set()
        olds = {}
        for f in files:
            j = json.load(open(f, encoding='utf-8'))
            olds[f] = j
            allids.update(c['Id'] for c in j['Curves'] if c['Target'] == 'Parameter')
        for f in files:
            name = os.path.basename(f)[:-len('.motion3.json')]
            anim = os.path.join(assets, name.lower() + '.anim')
            if not os.path.exists(anim):
                stats['no anim'] += 1
                continue
            old = dict(olds[f])
            old['_ids'] = sorted(allids)
            try:
                new, info = rebuild(anim, old)
            except Exception as e:                      # a clip this reader does not know: keep the old file
                new, info = None, f'error {e}'
            if new is None:
                stats['failed'] += 1
                fails.append((name, info))
                continue
            if info['unmatched']:
                fails.append((name, f"{info['unmatched']} bindings without an id (kept the rest)"))
            if not dry:
                if backup:
                    dst = os.path.join(backup, mid)
                    os.makedirs(dst, exist_ok=True)
                    if not os.path.exists(os.path.join(dst, os.path.basename(f))):
                        shutil.copy2(f, dst)
                json.dump(new, open(f, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
            stats['written'] += 1
        print(f'{mid}: {len(files)} motions', flush=True)
    print(stats)
    for n, why in fails[:40]:
        print('  ', n, why)
    if len(fails) > 40:
        print(f'   ... {len(fails) - 40} more')


if __name__ == '__main__':
    main()
