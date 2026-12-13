"""Extract background effects from adv_bg*.prefab.

Some backgrounds are prefabs: the background quad (1 x 1.33 world units) plus
Shuriken particle systems (dust motes, light rays) and/or quads drawn with
Sprite/SpriteShader (flow-mapped water, a distorted flag). This dumps, per
background, every ParticleSystem with the modules the viewer simulates, its
world transform relative to the quad and its renderer's texture and shader,
and every shader quad's material (keywords, floats, colours, textures).

  bgfx/<bg>.json   {quad, systems: [...], quads: [...]}   (backgrounds with effects only)
  bgfx/index.json  [bg names]
  bgfx/tex/<texture>.png

Screen effects (adv_ef_*.prefab, e.g. the black fog over a dying Subaru, and the
playfx one-shots: flash02, zangeki01/02, protect01...) are dumped the same way
when named, with their Animator states (clips that set the particle systems to
constant values) as {states: {clip: [{system, field, value}]}}. Their materials
and textures live in shared bundles (ef_adv_01.png...): they are resolved through
the prefab bundle's dependencies. Per system also: `group`, the order of the
nearest SortingGroup above it (1001 in front of the card, 2 behind), and for mesh
particles (renderMode 4) the mesh's name.

usage: extract_bg_fx.py <assets_dir> <out_dir> [bg / effect names...]
"""
import glob, json, math, os, sys, zlib
import UnityPy

MODULES = ('ShapeModule', 'EmissionModule', 'SizeModule', 'RotationModule', 'ColorModule', 'VelocityModule',
           'NoiseModule', 'UVModule', 'ForceModule', 'ClampVelocityModule', 'InheritVelocityModule')


def clean(v):
    """Typetree values as plain JSON: curves as [[time, value, inSlope, outSlope]...] (an infinite slope, Unity's
    stepped key, as null), no PPtrs."""
    if isinstance(v, dict):
        if 'm_Curve' in v:
            slope = lambda x: round(x, 5) if math.isfinite(x) else None
            return [[k['time'], k['value'], slope(k['inSlope']), slope(k['outSlope'])] for k in v['m_Curve']]
        if set(v) >= {'m_FileID', 'm_PathID'}:
            return None
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [clean(x) for x in v]
    if isinstance(v, float):
        return round(v, 5) if math.isfinite(v) else 0
    return v


def quat_mul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def quat_rot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    # v' = q v q*
    ix, iy, iz, iw = w * vx + y * vz - z * vy, w * vy + z * vx - x * vz, w * vz + x * vy - y * vx, -x * vx - y * vy - z * vz
    return (ix * w + iw * -x + iy * -z - iz * -y, iy * w + iw * -y + iz * -x - ix * -z, iz * w + iw * -z + ix * -y - iy * -x)


def world(objs, tf_id):
    """(position, scale, rotation) of a Transform in the prefab root's space."""
    chain = []
    while tf_id:
        t = objs[tf_id].read_typetree()
        chain.append(t)
        tf_id = t['m_Father']['m_PathID']
    pos, scale, rot = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0, 1.0)
    for t in reversed(chain[:-1]):                 # the root's own transform is the quad's (1, 1.33)
        lp = tuple(t['m_LocalPosition'][k] for k in 'xyz')
        ls = tuple(t['m_LocalScale'][k] for k in 'xyz')
        lr = tuple(t['m_LocalRotation'][k] for k in 'xyzw')
        p = quat_rot(rot, tuple(lp[i] * scale[i] for i in range(3)))
        pos = tuple(pos[i] + p[i] for i in range(3))
        scale = tuple(scale[i] * ls[i] for i in range(3))
        rot = quat_mul(rot, lr)
    root = chain[-1]
    return pos, scale, rot, tuple(root['m_LocalScale'][k] for k in 'xyz')


def rel_path(objs, tf_id):
    """A Transform's path below the prefab root ('Particle System/around'), as animation bindings name it."""
    names = []
    while tf_id:
        t = objs[tf_id].read_typetree()
        names.append(objs[t['m_GameObject']['m_PathID']].read_typetree()['m_Name'])
        tf_id = t['m_Father']['m_PathID']
    return '/'.join(reversed(names[:-1]))


def leaf_paths(v, prefix=''):
    """Dotted paths of a typetree's number fields (InitialModule.startSize.minScalar ...)."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from leaf_paths(x, f'{prefix}.{k}' if prefix else k)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        yield prefix


def animator_states(env, objs, systems, paths):
    """An effect's Animator clips that set its particle systems to constant values (the black
    fog's light / heavy / stop states): {clip: [{system, field, value}]}, field as in the
    system JSON (main.startSize.minScalar). Bindings name a GameObject path and a property
    path by CRC32; a clip's values are its streamed curves, then dense ones, then constants."""
    by_path = {zlib.crc32(rel.encode()): s for rel, s in paths.items()}
    states = {}
    for o in env.objects:
        if o.type.name != 'AnimationClip':
            continue
        tt = o.read_typetree()
        data = tt['m_MuscleClip']['m_Clip']['data']
        consts = data['m_ConstantClip']['data']
        binds = tt['m_ClipBindingConstant']['genericBindings']
        first_const = len(binds) - len(consts)
        sets = []
        for b, value in zip(binds[first_const:], consts):
            s = by_path.get(b['path'])
            if b['typeID'] != 198 or not s:            # ParticleSystem properties only
                continue
            prop = s['_props'].get(b['attribute'])
            if prop:
                module, rest = prop.split('.', 1)
                key = 'main' if module == 'InitialModule' else module[0].lower() + module[1:-6]
                sets.append({'system': s['name'], 'field': f'{key}.{rest}', 'value': round(value, 5)})
        states[tt['m_Name']] = sets
    return states


class Resolver:
    """PPtrs of a prefab bundle, local or in a dependency bundle (fx_inventory.Bundles)."""

    def __init__(self, assets, name, objs):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from fx_inventory import Bundles                # it imports this module: import here
        self.objs = objs
        self.B = Bundles(assets)
        self.B.load(name)

    def __call__(self, obj, ptr):
        if not ptr or not ptr.get('m_PathID'):
            return None
        if ptr['m_FileID'] == 0:
            return self.objs.get(ptr['m_PathID'])
        return self.B.resolve(obj.assets_file, ptr)


def save_mesh(obj, path):
    """A particle mesh as {v: [x, y, z, ...], uv: [u, v, ...], i: [triangle indices]} (from UnityPy's OBJ export;
    the export mirrors x, which is undone here so that v is in Unity's space)."""
    if os.path.exists(path):
        return
    vs, vts, idx, verts, uvs = [], [], [], [], []
    seen = {}
    for line in obj.read().export().splitlines():
        a = line.split()
        if not a:
            continue
        if a[0] == 'v':
            vs.append([-float(a[1]), float(a[2]), float(a[3])])
        elif a[0] == 'vt':
            vts.append([float(a[1]), float(a[2])])
        elif a[0] == 'f':
            face = []
            for corner in a[1:]:
                k = corner.split('/')
                key = (int(k[0]), int(k[1]) if len(k) > 1 and k[1] else int(k[0]))
                if key not in seen:
                    seen[key] = len(verts)
                    verts.append(vs[key[0] - 1])
                    uvs.append(vts[key[1] - 1] if vts else [0, 0])
                face.append(seen[key])
            for j in range(1, len(face) - 1):
                idx += [face[0], face[j + 1], face[j]]       # mirrored x: restore the winding
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({'v': [round(c, 5) for v in verts for c in v], 'uv': [round(c, 5) for t in uvs for c in t], 'i': idx},
              open(path, 'w'))


def sorting_group(objs, tf_id):
    """The order of the nearest SortingGroup on a Transform's GameObject or above it (None without one)."""
    while tf_id:
        t = objs[tf_id].read_typetree()
        go = objs[t['m_GameObject']['m_PathID']].read_typetree()
        for c in go['m_Component']:
            o = objs.get(c['component']['m_PathID'])
            if o is not None and o.type.name == 'SortingGroup':
                return o.read_typetree().get('m_SortingOrder', 0)
        tf_id = t['m_Father']['m_PathID']
    return None


ORDER_OVERRIDES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'analysis', 'overrides', 'fx_draw_order.json')


def main():
    assets, out = sys.argv[1], sys.argv[2]
    if not sys.argv[3:]:                               # a full run starts clean
        for p in glob.glob(os.path.join(out, 'adv_bg*.json')):
            os.remove(p)
    os.makedirs(os.path.join(out, 'tex'), exist_ok=True)
    names = sys.argv[3:] or [os.path.basename(p)[:-7] for p in glob.glob(os.path.join(assets, 'adv_bg*.prefab'))]
    order_fix = json.load(open(ORDER_OVERRIDES, encoding='utf-8')) if os.path.exists(ORDER_OVERRIDES) else {}
    for bg in names:
        path = os.path.join(assets, bg + '.prefab')
        if not os.path.exists(path):
            continue
        # an effect prefab keeps its textures in a companion bundle (adv_ef_black_fog.psd)
        env = UnityPy.load(*[f for f in (path, os.path.join(assets, bg + '.psd')) if os.path.exists(f)])
        objs = {o.path_id: o for o in env.objects}
        resolve = Resolver(assets, bg + '.prefab', objs)
        root_scale = (1.0, 4 / 3, 1.0)
        systems, paths = [], {}
        for o in env.objects:
            if o.type.name != 'ParticleSystem':
                continue
            ps = o.read_typetree()
            go = objs[ps['m_GameObject']['m_PathID']].read_typetree()
            comps = [objs.get(c['component']['m_PathID']) for c in go['m_Component']]
            tf = next(c for c in comps if c and c.type.name == 'Transform')
            pos, scale, rot, root_scale = world(objs, tf.path_id)
            rend = next((c for c in comps if c and c.type.name == 'ParticleSystemRenderer'), None)
            r = {}
            if rend:
                rt = rend.read_typetree()
                r = {'renderMode': rt['m_RenderMode'], 'sortingOrder': rt.get('m_SortingOrder', 0),
                     'sortingFudge': rt.get('m_SortingFudge', 0), 'maxParticleSize': rt.get('m_MaxParticleSize', 0.5),
                     'lengthScale': rt.get('m_LengthScale', 2), 'velocityScale': rt.get('m_VelocityScale', 0)}
                r['alignment'] = rt.get('m_RenderAlignment', 0)   # 0 view, 1 world, 2 local, 3 facing, 4 velocity
                r['pivot'] = rt.get('m_Pivot')
                if rt['m_RenderMode'] == 4 and rt.get('m_Mesh'):
                    mesh = resolve(rend, rt['m_Mesh'])
                    if mesh:
                        r['mesh'] = mesh.peek_name()
                        save_mesh(mesh, os.path.join(out, 'mesh', r['mesh'] + '.json'))
                mat = resolve(rend, rt['m_Materials'][0]) if rt['m_Materials'] else None
                if mat:
                    md = mat.read_typetree()
                    r['material'] = md['m_Name']
                    r['queue'] = md.get('m_CustomRenderQueue', -1)   # -1: the shader's own queue
                    sh = resolve(mat, md['m_Shader'])
                    try:
                        r['shader'] = sh.read().m_ParsedForm.m_Name if sh else None
                    except Exception:
                        r['shader'] = sh.peek_name()
                    for name, env_ in md['m_SavedProperties']['m_TexEnvs']:
                        t = resolve(mat, env_['m_Texture'])
                        if name == '_MainTex' and t:
                            tex = t.read()
                            tex.image.save(os.path.join(out, 'tex', tex.m_Name + '.png'))
                            r['texture'] = tex.m_Name
                    r['colors'] = {n: c for n, c in md['m_SavedProperties']['m_Colors']}
                    r['floats'] = {n: f for n, f in md['m_SavedProperties']['m_Floats']}
            props = {zlib.crc32(p.encode()): p for m in ('InitialModule',) + MODULES for p in leaf_paths(ps[m], m)}
            paths[rel_path(objs, tf.path_id)] = None
            s = {'name': go['m_Name'], 'active': go['m_IsActive'], 'pos': pos, 'scale': scale, 'rot': rot,
                 'length': ps['lengthInSec'], 'looping': ps['looping'], 'prewarm': ps['prewarm'],
                 'playOnAwake': ps['playOnAwake'], 'simulationSpeed': ps['simulationSpeed'], 'scalingMode': ps['scalingMode'],
                 'startDelay': clean(ps['startDelay']), 'randomSeed': ps['randomSeed'], 'autoRandomSeed': ps['autoRandomSeed'],
                 'main': clean(ps['InitialModule']), 'renderer': clean(r), 'group': sorting_group(objs, tf.path_id)}
            for m in MODULES:
                if ps[m].get('enabled'):
                    s[m[0].lower() + m[1:-6]] = clean(ps[m])
            systems.append(s)
            paths[rel_path(objs, tf.path_id)] = {**s, '_props': props}
        # quads drawn with Sprite/SpriteShader (flow maps, flag distortion): material state for src/bgfx.js
        quads = []
        for o in env.objects:
            if o.type.name != 'MeshRenderer':
                continue
            mr = o.read_typetree()
            mat = objs.get(mr['m_Materials'][0]['m_PathID']) if mr['m_Materials'] else None
            if not mat:
                continue
            md = mat.read_typetree()
            if 'default' in md['m_Name'].lower():
                continue                                   # the plain background quad
            go = objs[mr['m_GameObject']['m_PathID']].read_typetree()
            tf = next(objs[c['component']['m_PathID']] for c in go['m_Component']
                      if c['component']['m_PathID'] in objs and objs[c['component']['m_PathID']].type.name == 'Transform')
            pos, scale, rot, root_scale = world(objs, tf.path_id)
            if tf.read_typetree()['m_Father']['m_PathID'] == 0:
                pos, scale = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)  # the root quad itself
            sp = md['m_SavedProperties']
            textures = {}
            for name, e in sp['m_TexEnvs']:
                t = objs.get(e['m_Texture']['m_PathID'])
                if t:
                    tex = t.read()
                    tex.image.save(os.path.join(out, 'tex', tex.m_Name + '.png'))
                    textures[name] = {'name': tex.m_Name, 'st': [e['m_Scale']['x'], e['m_Scale']['y'], e['m_Offset']['x'], e['m_Offset']['y']]}
            quads.append({'name': go['m_Name'], 'pos': pos, 'scale': scale,
                          'keywords': (md.get('m_ShaderKeywords') or '').split(),
                          'floats': {n: v for n, v in sp['m_Floats']}, 'colors': {n: clean(c) for n, c in sp['m_Colors']},
                          'textures': textures})
        if not systems and not quads:
            continue
        for s_ in systems:                                  # analysis/overrides/fx_draw_order.json (client captures)
            fix = order_fix.get(bg, {}).get(s_['name'])
            if fix:
                s_['renderer']['sortingFudgeAsset'] = s_['renderer'].get('sortingFudge')
                s_['renderer']['sortingFudge'] = fix['sortingFudge']
        fx = {'quad': root_scale, 'systems': systems, 'quads': quads}
        for o in env.objects:
            if o.type.name != 'MonoBehaviour':
                continue
            try:
                d = o.read_typetree()
                scr = objs.get(d['m_Script']['m_PathID'])
                if scr and scr.read_typetree().get('m_Name') == 'ParticleAutoDestroy' and d.get('m_keepTime', 0) > 0:
                    fx['keepTime'] = round(float(d['m_keepTime']), 3)
                    break
            except Exception:
                pass
        states = animator_states(env, objs, systems, paths)
        if states:
            fx['states'] = states
        json.dump(fx, open(os.path.join(out, bg + '.json'), 'w'), indent=1)
        print(bg, len(systems), 'systems:', ', '.join(f"{s['name']}({'/'.join(k for k in s if k in ('shape', 'emission', 'noise', 'velocity', 'color', 'size', 'rotation', 'uv', 'force'))})" for s in systems),
              '|', len(quads), 'shader quads:', ', '.join(f"{q['name']}[{' '.join(q['keywords'])}]" for q in quads))
    write_index(out)


def write_index(out):
    names = sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(out, 'adv_bg*.json')))
    json.dump(names, open(os.path.join(out, 'index.json'), 'w'), indent=0)


if __name__ == '__main__':
    main()
