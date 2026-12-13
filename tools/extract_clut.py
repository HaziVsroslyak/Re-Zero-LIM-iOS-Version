"""Extract the ADV character lighting (ADVLightingScriptableObject) per background.

The game's Live2D shader (Stella/Live2D Cubism/Rigel-Unlit) grades each card
through a 1024x32 colour LUT and multiplies it, in linear space, by a light
colour that runs from m_fadeColor at the bottom of the screen to m_color
higher up (ColorShiftSetter.SetLightingSetting picks CLUT_<background>.asset,
else CLUT_nop). This writes the parameters and the LUT images:

  clut/index.json    {name: {lut, fade, offset, colorScale, scale, color, fadeColor, blendColor, ...}}
  clut/<lut>.png

usage: extract_clut.py <assets_dir> <out_dir>
"""
import glob, json, os, sys
import UnityPy


def main():
    assets, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    luts = {}                                    # path id -> LUT name
    for f in glob.glob(os.path.join(assets, 'clut_*.png')):
        for o in UnityPy.load(f).objects:
            if o.type.name == 'Texture2D':
                tex = o.read()
                tex.image.save(os.path.join(out, tex.m_Name.lower() + '.png'))
                luts[o.path_id] = tex.m_Name.lower()
    index = {}
    for f in sorted(glob.glob(os.path.join(assets, 'clut_*.asset'))):
        for o in UnityPy.load(f).objects:
            if o.type.name != 'MonoBehaviour':
                continue
            t = o.read_typetree()
            rgba = lambda c: [round(c[k], 4) for k in 'rgba']
            index[t['m_Name'][len('CLUT_'):].lower()] = {
                'lut': luts.get(t['m_lookupTable']['m_PathID']),
                'fade': t['m_fade'], 'offset': t['m_fadeOffset'], 'colorScale': t['m_colorScale'], 'scale': t['m_scale'],
                'color': rgba(t['m_color']), 'fadeColor': rgba(t['m_fadeColor']), 'blendColor': rgba(t['m_blendColor']),
                'reverse': t['m_reverse'], 'legacy': t['m_legacy'], 'ghost': t['m_ghost'], 'shadow': t['m_shadow'],
            }
    json.dump(index, open(os.path.join(out, 'index.json'), 'w'), indent=1)
    print(len(index), 'lighting settings,', len(luts), 'LUTs; missing LUT:', [k for k, v in index.items() if not v['lut']][:10])


if __name__ == '__main__':
    main()
