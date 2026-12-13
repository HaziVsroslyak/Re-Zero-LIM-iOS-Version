"""Inventory of the ADV effect prefabs (adv_ef_*.prefab, lensflare01.prefab and the stray *_ef_* ones).

For every prefab: the GameObject tree (local transform, active), and per component what the viewer would need
to render it: particle systems (main / emission / shape / colour / size / sheet modules, cleaned as extract_bg_fx
does), renderers with material, shader and texture, SpriteRenderers / MeshRenderers, Animators with their
controller states and clips (length, loop), Canvas / SortingGroup placement, and MonoBehaviours with their script
class and fields (the effect scripts carry e.g. m_keepTime). Textures go to <tex_dir>/<prefab>/<name>.png.
Dependencies (textures, shaders in other bundles) are the names the prefab's AssetBundle object lists.

usage: fx_inventory.py <assets_dir> <out_json> <tex_dir> [prefab names...]   (default: all adv_ef_* + lensflare01)
Output JSON: {prefab: {...}} plus a table printed as markdown rows by `table.py`-style summary at the end.
"""
import glob, json, math, os, sys, zlib
import numpy as np
import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_bg_fx import MODULES  # noqa: E402


def clean(v):
    """Typetree values as plain JSON; curves as [[time, value, inSlope, outSlope]...]; no PPtrs."""
    if isinstance(v, dict):
        c = v.get('m_Curve')
        if isinstance(c, list) and all(isinstance(k, dict) and 'time' in k for k in c):
            return [[k['time'], k['value'], k['inSlope'], k['outSlope']] for k in c]
        if set(v) >= {'m_FileID', 'm_PathID'}:
            return None
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, float):
        return round(v, 5) if math.isfinite(v) else 0
    return v

BLEND = {0: 'zero', 1: 'one', 2: 'dstcolor', 3: 'srccolor', 4: 'oneminusdstcolor', 5: 'srcalpha', 6: 'dstalpha',
         7: 'oneminusdstalpha', 8: 'srcalphasaturate', 9: 'oneminussrccolor', 10: 'oneminussrcalpha'}


class Bundles:
    """A prefab's bundle plus its dependencies (named in the AssetBundle object), objects resolved by CAB name."""

    def __init__(self, assets):
        self.assets, self.cabs, self.loaded = assets, {}, set()

    def load(self, name):
        if name in self.loaded:
            return
        self.loaded.add(name)
        path = os.path.join(self.assets, name)
        if not os.path.exists(path):
            return
        env = UnityPy.load(path)
        if not hasattr(self, 'main'):
            self.main = env
        for f in env.files.values():
            for cab, sf in getattr(f, 'files', {}).items():
                if hasattr(sf, 'objects'):
                    self.cabs[cab.lower()] = sf
        for o in env.objects:
            if o.type.name == 'AssetBundle':
                for d in o.read_typetree().get('m_Dependencies', []):
                    self.load(d)

    def resolve(self, sf, ptr):
        if not ptr or not ptr.get('m_PathID'):
            return None
        if ptr['m_FileID'] == 0:
            return sf.objects.get(ptr['m_PathID'])
        ext = sf.externals[ptr['m_FileID'] - 1].path.split('/')[-1].lower()
        t = self.cabs.get(ext)
        return t.objects.get(ptr['m_PathID']) if t else None


def col(c):
    return [round(c['r'], 3), round(c['g'], 3), round(c['b'], 3), round(c['a'], 3)] if c else None


def minmax(v):
    """MinMaxCurve summary: state, constants or the curve's keys."""
    if not v:
        return None
    s = v['minMaxState']
    if s == 0:
        return {'const': round(v['scalar'], 4)}
    if s == 3:
        return {'between': [round(v['minScalar'], 4), round(v['scalar'], 4)]}
    mc = [[round(k['time'], 3), round(k['value'] * v['scalar'], 3)] for k in v['maxCurve']['m_Curve']]
    if s == 1:
        return {'curve': mc}
    return {'curves': mc, 'min': [[round(k['time'], 3), round(k['value'] * v['scalar'], 3)] for k in v['minCurve']['m_Curve']]}


def gradient(g):
    """Colour keys of a Gradient typetree as [(time, rgba)] for colours and alphas."""
    n, na = g['m_NumColorKeys'], g['m_NumAlphaKeys']
    cs = [(round(g[f'ctime{i}'] / 65535, 3), col(g[f'key{i}'])[:3]) for i in range(n)]
    al = [(round(g[f'atime{i}'] / 65535, 3), round(g[f'key{i}']['a'], 3)) for i in range(na)]
    return {'color': cs, 'alpha': al}


def start_color(m):
    s = m['minMaxState']
    if s == 0:
        return {'const': col(m['maxColor'])}
    if s == 2:
        return {'between': [col(m['minColor']), col(m['maxColor'])]}
    return {'gradient': gradient(m['maxGradient'])}


def tex_stats(img):
    """Alpha-weighted mean colour (hex), opaque share, size of a texture image."""
    a = np.asarray(img.convert('RGBA')).astype(float)
    w = a[..., 3:] / 255.0
    rgb = (a[..., :3] * w).sum((0, 1)) / max(w.sum(), 1e-6)
    return {'size': list(img.size), 'mean_rgb': '#%02x%02x%02x' % tuple(int(x) for x in rgb), 'coverage': round(float(w.mean()), 3),
            'lum': round(float((a[..., :3].mean(2) * w[..., 0]).sum() / max(w.sum(), 1e-6)), 1)}


def material(B, sf, ptr, tex_dir, texes):
    o = B.resolve(sf, ptr)
    if not o or o.type.name != 'Material':
        return None
    m = o.read_typetree()
    sh = B.resolve(o.assets_file, m['m_Shader'])
    shader = None
    if sh is not None:
        try:
            shader = sh.read().m_ParsedForm.m_Name
        except Exception:
            shader = sh.peek_name()
    sp = m['m_SavedProperties']
    out = {'name': m['m_Name'], 'shader': shader, 'keywords': (m.get('m_ShaderKeywords') or '').split(),
           'colors': {n: col(c) for n, c in sp['m_Colors']}, 'floats': {n: round(v, 4) for n, v in sp['m_Floats']},
           'textures': {}}
    if 'blend' not in out['floats'] and '_SrcBlend' in out['floats']:
        out['blend'] = [BLEND.get(int(out['floats']['_SrcBlend'])), BLEND.get(int(out['floats'].get('_DstBlend', 0)))]
    for name, e in sp['m_TexEnvs']:
        t = B.resolve(o.assets_file, e['m_Texture'])
        if t is None:
            continue
        tex = t.read()
        out['textures'][name] = {'name': tex.m_Name, 'st': [round(x, 4) for x in (e['m_Scale']['x'], e['m_Scale']['y'], e['m_Offset']['x'], e['m_Offset']['y'])]}
        if tex.m_Name not in texes:
            os.makedirs(tex_dir, exist_ok=True)
            try:
                img = tex.image
                img.save(os.path.join(tex_dir, tex.m_Name + '.png'))
                texes[tex.m_Name] = tex_stats(img)
            except Exception as ex:
                texes[tex.m_Name] = {'error': str(ex)}
    return out


def controller(B, sf, ptr):
    """States of an AnimatorController: name, clip, length, loop."""
    o = B.resolve(sf, ptr)
    if not o or o.type.name not in ('AnimatorController', 'AnimatorOverrideController'):
        return None
    t = o.read_typetree()
    tos = {h: n for h, n in t.get('m_TOS', [])}
    clips = []
    for p in t.get('m_AnimationClips', []):
        c = B.resolve(o.assets_file, p)
        if c is None:
            clips.append(None)
            continue
        ct = c.read_typetree()
        clips.append({'name': ct['m_Name'], 'length': round(ct['m_MuscleClip']['m_StopTime'], 4), 'loop': bool(ct['m_MuscleClip']['m_LoopTime']),
                      'sampleRate': ct.get('m_SampleRate')})
    states = []
    try:
        c = t['m_Controller']
        for sm in c['m_StateMachineArray']:
            for st in sm['data']['m_StateConstantArray']:
                d = st['data']
                clip = None
                for blend in d.get('m_BlendTreeConstantArray', []):
                    nodes = blend['data']['m_NodeArray']
                    ci = nodes[0]['data'].get('m_ClipID', -1) if nodes else -1
                    clip = clips[ci] if 0 <= ci < len(clips) else None
                states.append({'name': tos.get(d['m_NameID'], d['m_NameID']), 'clip': clip, 'speed': d.get('m_Speed')})
        defaults = [sm['data'].get('m_DefaultState') for sm in c['m_StateMachineArray']]
    except Exception as ex:
        defaults = [str(ex)]
    return {'name': t['m_Name'], 'clips': clips, 'states': states, 'default_state_index': defaults,
            'params': [tos.get(p['data'].get('m_NameID'), '') if isinstance(p, dict) and 'data' in p else '' for p in
                       t.get('m_Controller', {}).get('m_Values', {}).get('data', {}).get('m_ValueArray', [])]
            if isinstance(t.get('m_Controller', {}).get('m_Values'), dict) else []}


def ps_summary(ps, rend):
    im = ps['InitialModule']
    s = {'duration': round(ps['lengthInSec'], 3), 'looping': bool(ps['looping']), 'prewarm': bool(ps['prewarm']),
         'playOnAwake': bool(ps['playOnAwake']), 'speed': ps['simulationSpeed'], 'delay': minmax(ps['startDelay']),
         'lifetime': minmax(im['startLifetime']), 'startSpeed': minmax(im['startSpeed']), 'startSize': minmax(im['startSize']),
         'startRotation': minmax(im['startRotation']), 'color': start_color(im['startColor']), 'maxParticles': im['maxNumParticles'],
         'gravity': minmax(im['gravityModifier']), 'simSpace': im['moveWithTransform'] if 'moveWithTransform' in im else ps.get('moveWithTransform'),
         'scalingMode': ps['scalingMode']}
    e = ps['EmissionModule']
    if e['enabled']:
        s['emission'] = {'rate': minmax(e['rateOverTime']), 'bursts': [[round(b['time'], 3), minmax(b['countCurve'])] for b in e['m_Bursts'][:e['m_BurstCount']]]}
    sh = ps['ShapeModule']
    if sh['enabled']:
        s['shape'] = {'type': sh['type'], 'angle': round(sh['angle'], 3), 'radius': clean(sh.get('radius')),
                      'scale': [sh['m_Scale'][k] for k in 'xyz'], 'rotation': [sh['m_Rotation'][k] for k in 'xyz']}
    c = ps['ColorModule']
    if c['enabled']:
        s['colorOverLifetime'] = gradient(c['gradient']['maxGradient'])
    z = ps['SizeModule']
    if z['enabled']:
        s['sizeOverLifetime'] = minmax(z['curve'])
    u = ps['UVModule']
    if u['enabled']:
        s['sheet'] = {'tiles': [u['tilesX'], u['tilesY']], 'animationType': u['animationType'], 'cycles': u['cycles'], 'fps': u['fps'],
                      'frameOverTime': minmax(u['frameOverTime'])}
    for m in ('VelocityModule', 'NoiseModule', 'ForceModule', 'RotationModule', 'ClampVelocityModule', 'InheritVelocityModule'):
        if ps[m].get('enabled'):
            s.setdefault('modules', []).append(m[:-6])
    for m in ('LightsModule', 'TrailModule', 'SubModule', 'CollisionModule', 'TriggerModule', 'ExternalForcesModule', 'RotationBySpeedModule',
              'ColorBySpeedModule', 'SizeBySpeedModule', 'LifetimeByEmitterSpeedModule'):
        if isinstance(ps.get(m), dict) and ps[m].get('enabled'):
            s.setdefault('modules', []).append(m[:-6])
    return s


def inventory(assets, name, tex_root):
    B = Bundles(assets)
    B.load(name + '.prefab' if not name.endswith('.prefab') else name)
    main = B.main
    sf = next(g for f in main.files.values() for g in getattr(f, 'files', {}).values() if hasattr(g, 'objects') and any(o.type.name == 'GameObject' for o in g.objects.values()))
    objs = sf.objects
    tex_dir = os.path.join(tex_root, name)
    texes = {}
    gos = {}
    for o in objs.values():
        if o.type.name == 'GameObject':
            gos[o.path_id] = o.read_typetree()
    # transforms
    tf_of_go, father = {}, {}
    for o in objs.values():
        if o.type.name in ('Transform', 'RectTransform'):
            t = o.read_typetree()
            tf_of_go[t['m_GameObject']['m_PathID']] = (o.path_id, t)
    nodes = {}

    def comps(go):
        for c in go['m_Component']:
            o = objs.get(c['component']['m_PathID'])
            if o is not None:
                yield o

    def node(gid):
        go = gos[gid]
        pid, t = tf_of_go[gid]
        n = {'name': go['m_Name'], 'active': bool(go['m_IsActive']), 'layer': go['m_Layer'],
             'pos': [round(t['m_LocalPosition'][k], 4) for k in 'xyz'], 'scale': [round(t['m_LocalScale'][k], 4) for k in 'xyz'],
             'rot': [round(t['m_LocalRotation'][k], 4) for k in 'xyzw'], 'components': []}
        if 'm_AnchoredPosition' in t:
            n['rect'] = {'anchored': [t['m_AnchoredPosition']['x'], t['m_AnchoredPosition']['y']], 'size': [t['m_SizeDelta']['x'], t['m_SizeDelta']['y']],
                         'anchorMin': [t['m_AnchorMin']['x'], t['m_AnchorMin']['y']], 'anchorMax': [t['m_AnchorMax']['x'], t['m_AnchorMax']['y']]}
        rends = {}
        for o in comps(go):
            ty = o.type.name
            if ty in ('ParticleSystemRenderer', 'SpriteRenderer', 'MeshRenderer', 'SkinnedMeshRenderer', 'TrailRenderer', 'LineRenderer'):
                rends[ty] = o
        for o in comps(go):
            ty = o.type.name
            if ty in ('GameObject', 'Transform', 'RectTransform', 'MeshFilter') or ty.endswith('Renderer') and ty != 'ParticleSystemRenderer':
                if ty in ('SpriteRenderer', 'MeshRenderer', 'SkinnedMeshRenderer', 'TrailRenderer', 'LineRenderer'):
                    r = o.read_typetree()
                    mats = [material(B, sf, m, tex_dir, texes) for m in r.get('m_Materials', [])]
                    n['components'].append({'type': ty, 'sortingLayer': r.get('m_SortingLayerID'), 'sortingOrder': r.get('m_SortingOrder'),
                                           'materials': mats, 'color': col(r['m_Color']) if 'm_Color' in r else None})
                continue
            if ty == 'ParticleSystem':
                ps = o.read_typetree()
                rt = rends.get('ParticleSystemRenderer')
                r = rt.read_typetree() if rt else {}
                mats = [material(B, sf, m, tex_dir, texes) for m in r.get('m_Materials', [])]
                n['components'].append({'type': ty, 'summary': ps_summary(ps, r), 'full': clean({k: v for k, v in ps.items() if k in MODULES or k == 'InitialModule' or not isinstance(v, (dict, list))}),
                                        'renderer': {'renderMode': r.get('m_RenderMode'), 'sortingOrder': r.get('m_SortingOrder'),
                                                     'sortingLayer': r.get('m_SortingLayerID'), 'maxParticleSize': r.get('m_MaxParticleSize'),
                                                     'lengthScale': r.get('m_LengthScale'), 'velocityScale': r.get('m_VelocityScale'),
                                                     'materials': mats}})
            elif ty == 'ParticleSystemRenderer':
                continue
            elif ty == 'Animator':
                a = o.read_typetree()
                n['components'].append({'type': ty, 'controller': controller(B, sf, a['m_Controller']), 'enabled': a.get('m_Enabled')})
            elif ty == 'Animation':
                a = o.read_typetree()
                cl = []
                for p in a.get('m_Animations', []):
                    c = B.resolve(sf, p)
                    if c:
                        ct = c.read_typetree()
                        cl.append({'name': ct['m_Name'], 'length': round(ct['m_MuscleClip']['m_StopTime'], 4), 'loop': bool(ct['m_MuscleClip']['m_LoopTime'])})
                n['components'].append({'type': ty, 'clips': cl, 'playAuto': a.get('m_PlayAutomatically')})
            elif ty == 'MonoBehaviour':
                raw = o.read_typetree()
                sc = B.resolve(sf, raw['m_Script'])
                cls = sc.read().m_ClassName if sc else None
                n['components'].append({'type': 'MonoBehaviour', 'script': cls, 'fields': clean({k: v for k, v in raw.items() if k not in ('m_GameObject', 'm_Script', 'm_Name', 'm_Enabled', 'm_EditorHideFlags', 'm_EditorClassIdentifier')})})
            else:
                try:
                    raw = clean(o.read_typetree())
                    raw = {k: v for k, v in raw.items() if k not in ('m_GameObject',) and not isinstance(v, (dict, list))}
                except Exception:
                    raw = {}
                n['components'].append({'type': ty, **raw})
        n['children'] = [node(c) for c in
                         [g for g, (p, tt) in tf_of_go.items() if objs.get(tt['m_Father']['m_PathID']) is not None and
                          objs[tt['m_Father']['m_PathID']].read_typetree()['m_GameObject']['m_PathID'] == gid]]
        return n

    root_gid = next(g for g, (p, t) in tf_of_go.items() if t['m_Father']['m_PathID'] == 0)
    tree = node(root_gid)
    return {'tree': tree, 'textures': texes, 'deps': sorted(B.loaded)}


def walk(n, f, path=''):
    p = f'{path}/{n["name"]}' if path else n['name']
    f(n, p)
    for c in n['children']:
        walk(c, f, p)


def life_end(s):
    """Latest end of a particle system's emission in seconds, None for looping."""
    if s['looping']:
        return None
    d = (s['delay'] or {}).get('const', 0) or (s['delay'] or {}).get('between', [0, 0])[1]
    lt = s['lifetime'] or {}
    life = lt.get('const', 0) or (lt.get('between') or [0, 0])[1] or max([k[1] for k in lt.get('curve', [[0, 0]])] + [0])
    return d + s['duration'] + life


def row(name, inv):
    layers, loop, ends, states, clips, cols, dur_clip = [], False, [], [], [], [], []
    scripts, roots = [], []

    def f(n, path):
        nonlocal loop
        for c in n['components']:
            if c['type'] == 'ParticleSystem':
                layers.append(n['name'])
                s = c['summary']
                loop = loop or s['looping']
                e = life_end(s)
                ends.append(e)
                cols.append(s['color'])
            if c['type'] == 'Animator' and c.get('controller'):
                states.extend(s['name'] for s in c['controller']['states'])
                for cl in c['controller']['clips']:
                    if cl:
                        clips.append(f"{cl['name']} {cl['length']}s{'*' if cl['loop'] else ''}")
            if c['type'] == 'Animation':
                clips.extend(f"{cl['name']} {cl['length']}s{'*' if cl['loop'] else ''}" for cl in c['clips'])
            if c['type'] == 'MonoBehaviour':
                scripts.append((c['script'] or '?') + ''.join(f" {k}={v}" for k, v in c['fields'].items() if isinstance(v, (int, float))))
            if c['type'] in ('SpriteRenderer', 'MeshRenderer'):
                layers.append(n['name'] + '(' + c['type'][:-8].lower() + ')')
            if c['type'] in ('Canvas', 'SortingGroup'):
                roots.append(c['type'] + (f" order {c.get('m_SortingOrder')}" if 'm_SortingOrder' in c else ''))

    walk(inv['tree'], f)
    finite = [e for e in ends if e is not None]
    dur = 'loop' if loop else (f'{max(finite):.1f}s' if finite else '')
    texs = ', '.join(f"{k}({v['size'][0]}x{v['size'][1]}) {v.get('mean_rgb', '')}" for k, v in inv['textures'].items())
    return {'prefab': name, 'layers': layers, 'textures': texs, 'duration': dur, 'loop': loop, 'states': states, 'clips': clips,
            'scripts': scripts, 'roots': roots}


def hexc(c):
    return '#%02x%02x%02x' % tuple(int(round(max(0, min(1, x)) * 255)) for x in c[:3])


def start_hexes(c):
    if 'const' in c:
        return [hexc(c['const'])]
    if 'between' in c:
        return [hexc(x) for x in c['between']]
    return [hexc(k[1]) for k in c['gradient']['color'][:2]]


def table(inv_path):
    """Markdown table of the inventory."""
    inv = json.load(open(inv_path))
    print('| prefab | layers | textures (size, mean colour) | duration | loop / one-shot | colours (start) | states, clips | scripts | root |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for name, d in inv.items():
        if 'tree' not in d:
            print(f'| {name} | error {d.get("error")} |')
            continue
        r = row(name, d)
        cols = []
        walk(d['tree'], lambda n, p: [cols.extend(start_hexes(c['summary']['color'])) for c in n['components'] if c['type'] == 'ParticleSystem'])
        cols = list(dict.fromkeys(cols))[:4]
        keep = [float(x.split('=')[1]) for x in r['scripts'] if 'm_keepTime=' in x]
        dur = r['duration'] + (f' (+keep {keep[0]:g}s)' if keep and keep[0] else '')
        lay = r['layers']
        names = ', '.join(lay[:4]) + (f' +{len(lay) - 4}' if len(lay) > 4 else '')
        sc = '; '.join(x for x in r['scripts'] if 'm_keepTime=0.0' not in x)
        t = d['tree']
        root = f"scale {t['scale']}" + ('; ' + ', '.join(r['roots']) if r['roots'] else '')
        print(f"| {name[7:] if name.startswith('adv_ef_') else name} | {len(lay)}: {names} | {r['textures'] or '-'} | {dur or '-'} | "
              f"{'loop' if r['loop'] else 'one-shot'} | {' '.join(cols) or '-'} | {'; '.join(r['states'] + r['clips']) or '-'} | {sc or '-'} | {root} |")


def main():
    if sys.argv[1] == 'table':
        return table(sys.argv[2])
    assets, out, tex_root = sys.argv[1], sys.argv[2], sys.argv[3]
    names = sys.argv[4:] or sorted(os.path.basename(p)[:-7] for p in glob.glob(os.path.join(assets, 'adv_ef_*.prefab')) + [os.path.join(assets, 'lensflare01.prefab')])
    res = json.load(open(out)) if os.path.exists(out) and sys.argv[4:] else {}
    for n in names:
        try:
            res[n] = inventory(assets, n, tex_root)
            r = row(n, res[n])
            print(n, '|', len(r['layers']), 'layers |', r['duration'], '|', r['states'], '|', r['scripts'], flush=True)
        except Exception as ex:
            import traceback
            traceback.print_exc()
            res[n] = {'error': str(ex)}
    json.dump(res, open(out, 'w'))


if __name__ == '__main__':
    main()
