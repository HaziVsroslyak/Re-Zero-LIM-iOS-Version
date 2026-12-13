"""Turn the SDF BMFont atlases (extract_fonts.py) into plain anti-aliased alpha
atlases for PixiJS 6 BitmapText, which has no SDF shader.

The distance field's edge is at 0.5; a smoothstep a little either side gives
~1px anti-aliasing at the game's text sizes (36-40px vs the 37pt atlas).

usage: font_bitmap.py <fonts_dir>
"""
import glob, os, re, sys
import numpy as np
from PIL import Image

EDGE = 0.08


def main():
    d = sys.argv[1]
    for png in glob.glob(os.path.join(d, '*_SDF.png')):
        a = np.asarray(Image.open(png).getchannel('A')).astype(np.float32) / 255.0
        t = np.clip((a - (0.5 - EDGE)) / (2 * EDGE), 0, 1)
        t = t * t * (3 - 2 * t)
        rgba = np.zeros(a.shape + (4,), np.uint8)
        rgba[..., :3] = 255
        rgba[..., 3] = (t * 255).astype(np.uint8)
        out = png.replace('_SDF.png', '.png')
        Image.fromarray(rgba).save(out, optimize=True)
        fnt = open(png[:-4] + '.fnt', encoding='utf-8').read()
        face = re.search(r'face="([^"]+)"', fnt).group(1).replace('_SDF', '')
        fnt = re.sub(r'face="[^"]+"', f'face="{face}"', fnt, count=1)
        fnt = fnt.replace(os.path.basename(png), os.path.basename(out))
        fnt = re.sub(r'<distanceField[^>]*/>\n?', '', fnt)
        open(out[:-4] + '.fnt', 'w', encoding='utf-8').write(fnt)
        print(os.path.basename(out), face)


if __name__ == '__main__':
    main()
