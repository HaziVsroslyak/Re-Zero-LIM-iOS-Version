"""Download the 20 unreleased (未公開カード) card illustrations from the Wayback Machine archive of
the official Re:Zero LiM Card Gallery into archive/external/card_gallery_unreleased/.

Run once before viewer/tools/extract_gallery.py. Already-downloaded images are skipped.

usage: fetch_unreleased_cards.py
"""
import json, os, sys, time, urllib.request
from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
DIR = os.path.join(ROOT, 'archive', 'external', 'card_gallery_unreleased')
MANIFEST = os.path.join(DIR, 'manifest.json')
BASE_ORIG = 'https://re-zero-rezelos.jp/campaign/card_gallery/assets/images/common/gallery/card/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'


def fetch_one(ts, fname):
    out = os.path.join(DIR, fname)
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        return 'cached'
    url = f'https://web.archive.org/web/{ts}id_/{BASE_ORIG}{fname}'
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            tmp = out + '.part'
            with open(tmp, 'wb') as f:
                f.write(data)
            with Image.open(tmp) as im:
                im.verify()
            os.replace(tmp, out)
            time.sleep(0.35)
            return 'downloaded'
        except Exception as e:
            if attempt == 3:
                raise RuntimeError(f'{fname}: {e}') from e
            time.sleep(2 * (attempt + 1))


def main():
    manifest = json.load(open(MANIFEST, encoding='utf-8'))
    os.makedirs(DIR, exist_ok=True)
    got, cached, errors = 0, 0, []
    for m in manifest:
        for key, ts_key in (('before', 'before_ts'), ('after', 'after_ts')):
            try:
                st = fetch_one(m[ts_key], m[key])
                if st == 'downloaded':
                    got += 1
                else:
                    cached += 1
            except Exception as e:
                errors.append(str(e))
                print('   failed', e, flush=True)
    print(f'-- unreleased cards: {got} downloaded, {cached} cached, {len(errors)} failed', flush=True)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
