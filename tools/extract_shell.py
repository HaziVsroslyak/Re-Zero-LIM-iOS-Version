"""Extract what the game shell (viewer/src/shell/) needs: the client's menu prefabs, their sprites and UI clips, the UI text
table, the common menu background and the list of music tracks (docs/notes/launcher.md).

Steps (each skips what is already there):
  1. assets/bin/Data from the APK into archive/files/apk_data (a new folder), with Unity's .split files joined
  2. an index of every named object there: viewer/extract/apk_index_full.json, merged into apk_index.json (prefab_dump,
     extract_ui_anims and extract_fonts look names up in it)
  3. the prefabs (prefab_dump.py) into viewer/extract, then prefabs + sprites copied into viewer/public/ui
  4. the UI clips (extract_ui_anims.py) into viewer/public/ui/anims
  5. the text table (ab.txt, TextAsset "ab": key -> Japanese) as viewer/public/ui/text.json
  6. bg_common_01 (the menus' background) as viewer/public/ui/bg_common_01.png
  7. viewer/public/data/bgm_list.json: the music tracks in viewer/public/bgm, the home track first

usage: extract_shell.py
"""
import glob, json, os, shutil, subprocess, sys, zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
APK = os.path.join(ROOT, 'apk', 're-zero-lost-in-memories-1-19-7.apk')
DATA = os.path.join(ROOT, 'archive', 'files', 'apk_data')
ASSETS = os.path.join(ROOT, 'archive', 'files', 'AssetBundle', 'assets')
EXTRACT = os.path.join(ROOT, 'viewer', 'extract')
PUBLIC = os.path.join(ROOT, 'viewer', 'public')
TOOLS = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

PREFABS = ['home_ui', 'home_bg', 'home_main_btn', 'home_main_btn_02', 'home_main_btn_03', 'home_main_s_btn', 'home_balloon_cell',
           'home_balloon_l', 'menu_home_chara_ui', 'menu_home_chara_cell', 'menu_option_ui', 'menu_option_drama_dialog_ui',
           'menu_option_3slide_cell', 'menu_option_4slide_cell', 'menu_option_check_cell', 'menu_dialog_ui', 'menu_ui',
           'menu_btn', 'menu_cell', 'adv_select_ui', 'adv_select_cell', 'adv_section_select_ui', 'adv_section_part_ui_01',
           'adv_section_part_ui_02', 'adv_section_chart_ui', 'btn_back_home', 'common_dialog', 'title_ui']
CLIPS = ['home_ui_entry', 'home_ui_out', 'home_ui_balloon_entry', 'home_ui_balloon_out', 'btn_home_main_entry', 'btn_home_main_out',
         'home_main_btn_02_Pressed', 'home_main_btn_02_Normal', 'menu_option_drama_dialog_entry', 'menu_option_drama_dialog_out',
         'menu_home_chara_ui_entry', 'menu_home_chara_ui_out', 'adv_select_ui_entry', 'adv_select_ui_out', 'adv_select_cell_entry',
         'adv_select_cell_pressed', 'adv_section_select_ui_entry', 'adv_section_select_ui_out', 'btn_back_home_entry',
         'btn_back_home_out', 'menu_ui_entry', 'menu_ui_out', 'title_ui_entry']
HOME_BGM = 'bgm_sim_home'          # the client's home track (Stella.Scenes.Home2: "bgm_sim_home")

def step(msg):
    print(f'-- {msg}', flush=True)


def apk_data():
    if os.path.exists(os.path.join(DATA, 'globalgamemanagers.assets')):
        return
    step(f'extracting assets/bin/Data from the APK into {DATA}')
    if os.path.exists(DATA) and os.listdir(DATA):
        sys.exit(f'{DATA} exists and is not empty: remove it or finish it by hand')
    os.makedirs(DATA, exist_ok=True)
    with zipfile.ZipFile(APK) as z:
        for i in z.infolist():
            if i.filename.startswith('assets/bin/Data/') and not i.is_dir():
                p = os.path.join(DATA, i.filename[len('assets/bin/Data/'):])
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, 'wb') as f:
                    f.write(z.read(i))
    # Unity splits large serialized files (x.assets.split0..N); UnityPy reads the joined file
    for first in glob.glob(os.path.join(DATA, '*.split0')):
        base = first[:-len('.split0')]
        n = len(glob.glob(base + '.split*'))
        with open(base, 'wb') as out:
            for k in range(n):
                with open(f'{base}.split{k}', 'rb') as part:
                    out.write(part.read())


def index():
    full = os.path.join(EXTRACT, 'apk_index_full.json')
    if not os.path.exists(full):
        step('indexing the APK data (a few minutes)')
        import UnityPy
        rows = []
        for fn in sorted(os.listdir(DATA)):
            p = os.path.join(DATA, fn)
            if os.path.isdir(p) or len(fn) != 32:
                continue
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                tn = o.type.name
                if tn not in ('GameObject', 'Sprite', 'Texture2D', 'AnimationClip', 'AnimatorController', 'TextAsset', 'Font', 'MonoBehaviour'):
                    continue
                try:
                    n = o.peek_name() or ''
                except Exception:
                    n = ''
                rows.append([fn, o.path_id, tn, n])
        json.dump(rows, open(full, 'w', encoding='utf-8'), ensure_ascii=False)
    main_ix = os.path.join(EXTRACT, 'apk_index.json')
    a = json.load(open(main_ix, encoding='utf-8')) if os.path.exists(main_ix) else []
    seen = {(x[0], x[1]) for x in a}
    added = [x for x in json.load(open(full, encoding='utf-8')) if (x[0], x[1]) not in seen]
    if added:
        json.dump(a + added, open(main_ix, 'w', encoding='utf-8'), ensure_ascii=False)
        step(f'apk_index.json: {len(added)} objects added')


def prefabs():
    step('prefabs and sprites')
    subprocess.run([PY, '-I', '-X', 'utf8', os.path.join(TOOLS, 'prefab_dump.py'), DATA, EXTRACT, *PREFABS], check=True)
    ui = os.path.join(PUBLIC, 'ui')
    os.makedirs(os.path.join(ui, 'prefabs'), exist_ok=True)
    for n in PREFABS:
        shutil.copy2(os.path.join(EXTRACT, 'prefabs', n + '.json'), os.path.join(ui, 'prefabs', n + '.json'))
    for p in glob.glob(os.path.join(EXTRACT, 'sprites', '*.png')):
        dst = os.path.join(ui, os.path.basename(p))
        if not os.path.exists(dst):
            shutil.copy2(p, dst)
    sj = os.path.join(ui, 'sprites.json')
    old = json.load(open(sj, encoding='utf-8')) if os.path.exists(sj) else {}
    new = json.load(open(os.path.join(EXTRACT, 'sprites.json'), encoding='utf-8'))
    json.dump({**new, **old}, open(sj, 'w', encoding='utf-8'), indent=1)


def clips():
    step('UI clips')
    subprocess.run([PY, '-I', '-X', 'utf8', os.path.join(TOOLS, 'extract_ui_anims.py'), DATA, os.path.join(PUBLIC, 'ui', 'anims'), *CLIPS], check=True)


def bundle_objects(name, kind):
    import UnityPy
    env = UnityPy.load(os.path.join(ASSETS, name))
    return [o.read() for o in env.objects if o.type.name == kind]


def text_and_bg():
    out = os.path.join(PUBLIC, 'ui', 'text.json')
    if not os.path.exists(out):
        step('text table')
        for ta in bundle_objects('ab.txt', 'TextAsset'):
            s = ta.m_Script if isinstance(ta.m_Script, str) else bytes(ta.m_Script).decode('utf-8')
            table = json.loads(s)
            json.dump(table, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
            print(f'   {len(table)} keys')
    bg = os.path.join(PUBLIC, 'ui', 'bg_common_01.png')
    if not os.path.exists(bg):
        step('bg_common_01')
        bundle_objects('bg_common_01.png', 'Texture2D')[0].image.save(bg)


def bgm_list():
    names = sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(PUBLIC, 'bgm', '*.ogg')))
    names.sort(key=lambda n: (n != HOME_BGM, n))
    json.dump(names, open(os.path.join(PUBLIC, 'data', 'bgm_list.json'), 'w', encoding='utf-8'), indent=0)
    step(f'bgm_list.json: {len(names)} tracks')


if __name__ == '__main__':
    apk_data()
    index()
    prefabs()
    clips()
    text_and_bg()
    bgm_list()
