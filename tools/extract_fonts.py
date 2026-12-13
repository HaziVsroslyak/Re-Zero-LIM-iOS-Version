"""Convert TextMeshPro SDF font assets from the APK into BMFont (.fnt XML) + PNG
atlases with distanceField=sdf, which PixiJS renders natively.

usage: extract_fonts.py <apk_data_dir> <out_dir> <font asset name>...
"""
import json, os, sys
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prefab_dump import Dumper   # noqa: E402

EXTRACT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'extract')


def main():
    data_dir, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    idx = json.load(open(os.path.join(EXTRACT, 'apk_index.json'), encoding='utf-8'))
    d = Dumper(data_dir, EXTRACT)
    for name in sys.argv[3:]:
        f, pid = next((x[0], x[1]) for x in idx if x[2] == 'MonoBehaviour' and x[3] == name)
        af = d.file_objects(f)
        tt, cls = d.read_mb(af.objects[pid])
        atlas_ptr = (tt.get('m_AtlasTextures') or [tt.get('atlas')])[0]
        atlas = d.pptr(af, atlas_ptr).read()
        safe = name.replace(' ', '_')
        atlas.image.save(os.path.join(out, safe + '.png'))   # UnityPy already returns it top-down
        face = tt['m_FaceInfo']
        aw, ah = tt['m_AtlasWidth'], tt['m_AtlasHeight']
        pad = tt['m_AtlasPadding']
        glyphs = {g['m_Index']: g for g in tt['m_GlyphTable']}
        size = face['m_PointSize']
        lines = [f'<?xml version="1.0"?>', '<font>',
                 f'<info face={quoteattr(safe)} size="{size}" bold="0" italic="0" charset="" unicode="1" '
                 f'stretchH="100" smooth="1" aa="1" padding="{pad},{pad},{pad},{pad}" spacing="0,0"/>',
                 f'<common lineHeight="{face["m_LineHeight"]:.2f}" base="{face["m_AscentLine"]:.2f}" scaleW="{aw}" '
                 f'scaleH="{ah}" pages="1" packed="0"/>',
                 f'<pages><page id="0" file="{safe}.png"/></pages>',
                 f'<distanceField fieldType="sdf" distanceRange="{pad * 2}"/>']
        chars = []
        for c in tt['m_CharacterTable']:
            g = glyphs.get(c['m_GlyphIndex'])
            if not g:
                continue
            r, m = g['m_GlyphRect'], g['m_Metrics']
            # TMP rects are bottom-up in the atlas; BMFont is top-down. Include the padding.
            x, y = r['m_X'] - pad, ah - (r['m_Y'] + r['m_Height']) - pad
            w, h = r['m_Width'] + 2 * pad, r['m_Height'] + 2 * pad
            xo = m['m_HorizontalBearingX'] - pad
            yo = face['m_AscentLine'] - m['m_HorizontalBearingY'] - pad
            # glyphs on the atlas edge: keep the frame inside the texture (Pixi refuses otherwise)
            if x < 0:
                w += x; xo -= x; x = 0
            if y < 0:
                h += y; yo -= y; y = 0
            w, h = min(w, aw - x), min(h, ah - y)
            chars.append(f'<char id="{c["m_Unicode"]}" x="{x}" y="{y}" width="{w}" height="{h}" xoffset="{xo:.2f}" '
                         f'yoffset="{yo:.2f}" xadvance="{m["m_HorizontalAdvance"]:.2f}" page="0" chnl="15"/>')
        lines += [f'<chars count="{len(chars)}">'] + chars + ['</chars>', '</font>']
        open(os.path.join(out, safe + '.fnt'), 'w', encoding='utf-8').write('\n'.join(lines))
        print(name, len(chars), 'glyphs', f'{aw}x{ah}', 'pointSize', size, 'padding', pad)


if __name__ == '__main__':
    main()
