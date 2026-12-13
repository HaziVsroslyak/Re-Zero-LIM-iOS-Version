"""The client's built-in side wipes for the viewer (V1/V2, 2026-11-16).

`wipeout,<name>` with a name other than wipe_adv_effect goes to WipeAPI, which builds the transition from the APK's
Resources/Prefabs/Transition/<name> (docs/client-spec.md, wipeout). wipe_side_L / wipe_side_R are a full-screen RawImage with
material UI-Fade-Texture (_Scale 5, _Range 1) and a rule texture (450x600, the rule in alpha, constant down each column).
The client capture probe_wipe (W7, 42.6-44.2 s) is reproduced by
    cover(x) = clamp((rule(x) - 1 + p * (1 + 1/scale)) * scale, 0, 1)
with p rising 0 -> 1 over 0.65 s on wipeout and falling back on wipein (mean abs error <= 0.08 on every frame). The p curve
is that capture's per-frame fit: the asset holds the rule and the softness, the clock was not read from the code.

usage: extract_wipes.py <apk> <scratch dir (new, empty)> <out json>
writes {"wipe_side_l": {"rule": [450 values 0..1, left to right], "scale": 5}, ..., "p": [[s, p], ...]}
"""
import json, os, sys, zipfile
import numpy as np
import UnityPy

# transition name -> (asset file holding the prefab, asset file holding the rule texture), from the ResourceManager container
# of globalgamemanagers (prefabs/transition/wipe_side_l -> FileID 784 -> b71f..., its externals -> 04779e33...)
FILES = {'wipe_side_l': ('b71f9fd196a9e3743a9435b4a0908561', '04779e33adc437f488f2d41782242c49'),
         'wipe_side_r': ('f19852765ce89074f845367807f503c2', '443d57e26d29df14b9805488f1669395')}
SCALE = 5.0          # UI-Fade-Texture material (861a1b...): _Scale 5
# p per second after the command, client capture probe_wipe W7 wipeout (30 fps frames, start 42.597 s)
P = [[0.0, 0.0], [0.016, 0.065], [0.033, 0.14], [0.066, 0.335], [0.099, 0.45], [0.133, 0.54], [0.166, 0.605],
     [0.2, 0.665], [0.233, 0.715], [0.266, 0.755], [0.299, 0.785], [0.333, 0.815], [0.366, 0.85], [0.4, 0.87],
     [0.433, 0.885], [0.466, 0.905], [0.5, 0.92], [0.533, 0.94], [0.566, 0.955], [0.6, 0.97], [0.633, 0.985], [0.65, 1.0]]


def main():
    apk, scratch, out = sys.argv[1:4]
    os.makedirs(scratch, exist_ok=True)
    z = zipfile.ZipFile(apk)
    res = {'p': P}
    for name, (_, tex_file) in FILES.items():
        path = os.path.join(scratch, tex_file)
        if not os.path.exists(path):
            open(path, 'wb').write(z.read('assets/bin/Data/' + tex_file))
        env = UnityPy.load(path)
        tex = next(o.read() for o in env.objects if o.type.name == 'Texture2D')
        a = np.asarray(tex.image)[:, :, 3].astype(float) / 255          # PIL image: row 0 is the top
        col = a.mean(axis=0)
        assert a.std(axis=0).mean() < 0.05, f'{name}: the rule varies down the columns'
        res[name] = {'texture': tex.m_Name, 'rule': [round(v, 4) for v in col], 'scale': SCALE}
        print(name, tex.m_Name, tex.m_Width, 'x', tex.m_Height, 'rule at tenths:', [round(col[int(i * (len(col) - 1) / 9)], 2) for i in range(10)])
    json.dump(res, open(out, 'w'), indent=0)


if __name__ == '__main__':
    main()
