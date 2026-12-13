"""Dump Unity UI prefabs from the game APK to JSON + PNG sprites.

For each named root GameObject, writes <out>/prefabs/<name>.json: a tree of
  {name, active, rect: {anchorMin, anchorMax, pos, size, pivot, scale},
   components: [{type: <script class or Unity type>, ...fields}], children: [...]}
Sprites referenced by Image components are exported once to <out>/sprites/<name>.png
together with their border (9-slice) and pivot in sprites.json.

MonoBehaviour typetrees are stripped in the APK; they are regenerated from the
Il2CppDumper dummy DLLs (analysis/DummyDll).

usage: prefab_dump.py <apk_data_dir> <out_dir> <prefab name>...
"""
import json, os, struct, sys
import UnityPy
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator

DUMMY = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'analysis', 'DummyDll')
UNITY = '2019.4.21f1'
# bookkeeping fields with no bearing on how the UI looks or behaves
DROP = {'m_GameObject', 'm_Script', 'm_Name', 'm_OnCullStateChanged', 'm_RaycastTarget', 'm_Maskable',
        'm_havePropertiesChanged', 'm_isInputParsingRequired', 'm_inputSource', 'm_isRightToLeft',
        'm_isVolumetricText', 'm_hasFontAssetChanged', 'm_subTextObjects', 'm_textInfo', 'm_VertexBufferAutoSizeReduction'}


class FixedGenerator(TypeTreeGenerator):
    """The generated MonoBehaviour header leaves m_Enabled (1 byte) unaligned, so
    every later field reads 3 bytes early. Unity aligns it to 4 (meta 0x4000)."""

    def get_nodes_up(self, *a, **kw):
        node = super().get_nodes_up(*a, **kw)
        for c in node.m_Children:
            if c.m_Name == 'm_Enabled':
                c.m_MetaFlag |= 0x4000
        return node


class Dumper:
    def __init__(self, data_dir, out_dir):
        self.data_dir, self.out = data_dir, out_dir
        self.gen = FixedGenerator(UNITY)
        self.gen.load_local_dll_folder(DUMMY)
        self.envs, self.sprites, self.nodes = {}, {}, {}
        os.makedirs(os.path.join(out_dir, 'prefabs'), exist_ok=True)
        os.makedirs(os.path.join(out_dir, 'sprites'), exist_ok=True)

    def env(self, fname):
        if fname not in self.envs:
            e = UnityPy.load(os.path.join(self.data_dir, fname), os.path.join(self.data_dir, 'globalgamemanagers.assets'))
            e.typetree_generator = self.gen
            self.envs[fname] = e
        return self.envs[fname]

    def file_objects(self, fname):
        e = self.env(fname)
        af = next(f for f in e.files.values() for f in ([f] if hasattr(f, 'objects') else f.files.values())
                  if hasattr(f, 'objects') and any(o.path_id for o in f.objects.values())
                  and not f.name.startswith('globalgamemanagers'))
        return af

    def pptr(self, af, p):
        """Resolve a typetree PPtr dict within the asset file (or its externals)."""
        if not p or not p.get('m_PathID'):
            return None
        if p['m_FileID'] == 0:
            return af.objects.get(p['m_PathID'])
        ext = af.externals[p['m_FileID'] - 1]
        name = os.path.basename(ext.path)
        if name.lower() == 'globalgamemanagers.assets':
            e = self.env(next(iter(self.envs)) if self.envs else name)
            for f in e.files.values():
                if getattr(f, 'name', '').lower() == name.lower():
                    return f.objects.get(p['m_PathID'])
            return None
        if not os.path.exists(os.path.join(self.data_dir, name)):
            return None
        return self.file_objects(name).objects.get(p['m_PathID'])

    def resolve(self, af, v):
        """Replace object pointers with the target's name (and type) so the dump is readable."""
        if isinstance(v, dict):
            if set(v) == {'m_FileID', 'm_PathID'}:
                if not v['m_PathID']:
                    return None
                t = self.pptr(af, v)
                if t is None:
                    return {'unresolved': [v['m_FileID'], v['m_PathID']]}
                try:
                    return {'ref': t.peek_name() or '', 'refType': t.type.name}
                except Exception:
                    return {'refType': t.type.name}
            return {k: self.resolve(af, x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.resolve(af, x) for x in v]
        return v

    def read_mb(self, o):
        """Parse a MonoBehaviour: script pointer from the raw header (GameObject
        PPtr, m_Enabled + align, m_Script PPtr), fields via the fixed generator."""
        raw = o.get_raw_data()
        fid, pid = struct.unpack('<iq', raw[16:28])
        sf = o.assets_file if fid == 0 else self.pptr(o.assets_file, {'m_FileID': fid, 'm_PathID': pid})
        script = (sf.objects[pid] if fid == 0 else sf).read()
        full = f'{script.m_Namespace}.{script.m_ClassName}' if script.m_Namespace else script.m_ClassName
        key = (script.m_AssemblyName, full)
        if key not in self.nodes:
            self.nodes[key] = self.gen.get_nodes_up(script.m_AssemblyName, full)
        return o.read_typetree(self.nodes[key]), script.m_ClassName

    def sprite(self, obj):
        sp = obj.read()
        name = sp.m_Name
        if name not in self.sprites:
            try:
                img = sp.image
                img.save(os.path.join(self.out, 'sprites', name + '.png'))
                b = sp.m_Border
                self.sprites[name] = {'w': img.width, 'h': img.height,
                                      'border': [b.x, b.y, b.z, b.w],      # left, bottom, right, top
                                      'pivot': [sp.m_Pivot.x, sp.m_Pivot.y], 'ppu': sp.m_PixelsToUnits}
            except Exception as e:
                self.sprites[name] = {'error': str(e)}
        return name

    def node(self, af, go_obj):
        go = go_obj.read_typetree()
        out = {'name': go['m_Name'], 'active': bool(go.get('m_IsActive', 1)), 'components': [], 'children': []}
        kids = []
        for c in go['m_Component']:
            o = self.pptr(af, c['component'])
            if o is None:
                continue
            t = o.type.name
            if t == 'RectTransform':
                rt = o.read_typetree()
                out['rect'] = {k: rt[f'm_{k[0].upper() + k[1:]}'] for k in
                               ('anchorMin', 'anchorMax', 'anchoredPosition', 'sizeDelta', 'pivot', 'localScale', 'localRotation')}
                kids = rt['m_Children']
            elif t == 'Transform':
                kids = o.read_typetree()['m_Children']
            elif t == 'MonoBehaviour':
                try:
                    tt, cls = self.read_mb(o)
                except Exception as e:
                    if os.environ.get('PREFAB_DEBUG'):
                        import traceback; traceback.print_exc()
                    out['components'].append({'type': 'MonoBehaviour', 'error': str(e)[:120]})
                    continue
                comp = {'type': cls}
                for k, v in tt.items():
                    if k in DROP or (isinstance(v, list) and len(v) > 32):
                        continue
                    comp[k] = self.resolve(o.assets_file, v)
                sp = self.pptr(o.assets_file, tt.get('m_Sprite')) if tt.get('m_Sprite') else None
                if sp is not None:
                    comp['sprite'] = self.sprite(sp)
                out['components'].append(comp)
            elif t in ('CanvasGroup', 'Animator', 'Canvas'):
                tt = o.read_typetree()
                comp = {'type': t}
                if t == 'CanvasGroup':
                    comp['alpha'] = tt['m_Alpha']
                if t == 'Animator':
                    ctl = self.pptr(af, tt.get('m_Controller'))
                    comp['controller'] = ctl.read().m_Name if ctl else None
                out['components'].append(comp)
        for k in kids:
            t = self.pptr(af, k)
            if t is not None:
                gref = t.read_typetree()['m_GameObject']
                g = self.pptr(af, gref)
                if g is not None:
                    out['children'].append(self.node(af, g))
        return out

    def dump(self, fname, path_id, name):
        af = self.file_objects(fname)
        tree = self.node(af, af.objects[path_id])
        json.dump(tree, open(os.path.join(self.out, 'prefabs', name + '.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)


def main():
    data_dir, out_dir, names = sys.argv[1], sys.argv[2], sys.argv[3:]
    idx = json.load(open(os.path.join(out_dir, 'apk_index.json'), encoding='utf-8'))
    d = Dumper(data_dir, out_dir)
    # --sprites name...: sprites only referenced from scripts (e.g. SpriteSelect lists)
    want_sprites = names[0] == '--sprites'
    if want_sprites:
        names = names[1:]
    for n in names:
        if want_sprites:
            hits = [x for x in idx if x[2] == 'Sprite' and x[3] == n]
            if hits:
                af = d.file_objects(hits[0][0])
                d.sprite(af.objects[hits[0][1]])
            print(n, 'ok' if hits else 'NOT FOUND')
            continue
        hits = [x for x in idx if x[2] == 'GameObject' and x[3] == n]
        if not hits:
            print(n, 'NOT FOUND'); continue
        f, pid = hits[0][0], hits[0][1]
        try:
            d.dump(f, pid, n)
            print(n, 'ok')
        except Exception as e:
            import traceback; traceback.print_exc()
            print(n, 'FAILED', e)
    sj = os.path.join(out_dir, 'sprites.json')
    old = json.load(open(sj, encoding='utf-8')) if os.path.exists(sj) else {}
    old.update(d.sprites)
    json.dump(old, open(sj, 'w', encoding='utf-8'), indent=1)


if __name__ == '__main__':
    main()
