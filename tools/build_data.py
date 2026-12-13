"""Assemble the viewer's data folder (viewer/public/data).

  index.json                 chapters -> sections (names, routes, scene titles, file, rebuilt?)
  scenario/<file>.json       scenario_list per section (rebuilt ch0-1 keep their _src provenance)
  scenario/<file>.videos.json  clip subtitles (AdventureVideoData) where present
  reference/<video>.json     per recording: displayed lines with timestamps (for comparison)
  recordings.json            recording id -> playlist title, YouTube id

usage: build_data.py
"""
import collections, glob, json, os, re, shutil, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
A = os.path.join(ROOT, 'archive')
OUT = os.path.join(ROOT, 'viewer', 'public', 'data')


def write_json(path, obj, **kw):
    """Write only when the content changes, so a file's time says when it last changed (pipeline.py status reads it)."""
    text = json.dumps(obj, ensure_ascii=False, **kw)
    if os.path.exists(path) and open(path, encoding='utf-8').read() == text:
        return
    open(path, 'w', encoding='utf-8').write(text)


def norm(s):
    return re.sub(r'\[♪\]|\s', '', s or '')


# A section reference in an unlock text: "<route>  <section name>" (two spaces), e.g. 本編：ミミVer.  第7話-前編
REF = r'(\S+)\s+(第\S+?)'
COND_RES = {
    'clear': re.compile(rf'^{REF}をクリアする$'),                              # types 1, 2
    'with': re.compile(rf'^{REF}を「([^」]+)」でクリアする$'),                 # type 3
    'route': re.compile(rf'^{REF}の(.+)ルートをクリアする$'),                  # type 7
    'any': re.compile(rf'『{REF}「([^」]+)」』'),                               # type 4 (findall)
    'quest': re.compile(r'メインクエスト「(.+)」をクリアする'),                 # type 5
}


def refine_route(spec, route):
    """The route a path so far is on after a scene of `route`: the scene's route, unless the path already passed a more
    specific route of it (本編：True, then a 本編 scene: still 本編：True)."""
    if spec and route is not None and spec != route and spec.startswith(route + '：'):
        return spec
    return route if route is not None else spec


def progression(base, rebuilt):
    """The game's progression locks, from the master data (docs/notes/viewer-locks-chart.md):

    sections   AdventureSectionUnlockCondition, each text parsed into what it asks for: `all` conditions, each met by
               `any` of [section, route]; route null = the section cleared at all, else cleared ending in a scene of that
               route (本編：ユリウスVer. ...). The client evaluates none of this (the server did); SectionIcon.SetLockView
               shows types 1 and 2 as an unknown section (?), the rest as 開放条件 with the text.
    keys       AdventureScenarioBranchCondition: a key (key_name) opens a choice option in scene `source` leading to
               scene `target` (the scene the key is named after). Earned from the AdventureChallenge whose prize it is,
               else (medal exchange, a branch taken, ???) on clearing the section holding the locked option.
    locks      per rebuilt section: {scenario_id: {option: key id, or ids of which any opens it}}, the options whose path
               enters a key's target scene
    keyLines   per rebuilt section: {scenario_id: key id}, lines announcing 「…」の鍵を入手
    chapters   AdventureChapterUnlockCondition (condition 5: a main-quest stage, QuestBattleStage) and the shortcut key
    """
    import difflib
    from collections import defaultdict
    master = {s['id']: (ch['chapter_id'], s) for ch in base['AdventureSection'] for s in ch['section_list']}
    scene_of = {x['id']: (s['section_id'], x) for s in base['AdventureScene'] for x in s['scene_list']}
    scene_routes = defaultdict(set)
    for sec, x in scene_of.values():
        scene_routes[sec].add(x.get('route_name', ''))
    by_name = defaultdict(dict)
    for sid, (c, s) in master.items():
        by_name[c].setdefault((s['route_name'], norm(s['name'])), sid)

    def find(chap, route, name, cleared=None):
        # exact (route, name) in the chapter; else the section of that name on the route it is cleared with (type 4 names
        # 『本編  第7話[♪]「本編：ヴィルヘルムVer.」』 for 本編：ヴィルヘルムVer. 第7話[♪]); else one whose route extends the
        # given one; else exact in another chapter
        d, n = by_name[chap], norm(name)
        cands = [d.get((route, n)), d.get((cleared, n)) if cleared else None]
        cands += [sid for (r, nm), sid in d.items() if nm == n and norm(r).startswith(norm(route))]
        cands = [c for c in dict.fromkeys(cands) if c is not None]
        # with a route to clear it with, the candidate that has scenes on that route (本編 第7話-後編 has no ミミVer. scene;
        # 本編：ミミVer. 第7話-後編 does)
        hit = next((c for c in cands if cleared in scene_routes.get(c, ())), cands[0] if cands else None)
        if hit is None:
            hit = next((dd[(route, n)] for dd in by_name.values() if (route, n) in dd), None)
        return hit

    prev = defaultdict(list)                          # sections listing this one as next
    for sid, (c, s) in master.items():
        for n in s.get('next_section_id', []):
            prev[n].append(sid)
    sections, unresolved = {}, []
    for u in base['AdventureSectionUnlockCondition']:
        sid = u['section_id']
        chap = master.get(sid, (sid // 1000, None))[0]
        conds = []
        for c in u['unlock_condition_list']:
            text, t = c['text'], c['type']
            cond = {'type': t, 'text': text}
            m = COND_RES['with'].match(text) or COND_RES['route'].match(text)
            if m:
                cond['any'] = [[find(chap, m[1], m[2], m[3]), m[3]]]
            elif (m := COND_RES['clear'].match(text)):
                cond['any'] = [[find(chap, m[1], m[2]), None]]
            elif t == 4:
                cond['any'] = [[find(chap, r, n, r2), r2] for r, n, r2 in COND_RES['any'].findall(text)]
            elif (m := COND_RES['quest'].match(text)):
                # a battle (メインクエスト): the viewer has none; met once a section leading here is cleared
                cond['quest'] = m[1]
                cond['any'] = [[p, None] for p in prev.get(sid, [])]
            elif t == 8:
                cond['key'] = text.split('\n')[0]
            if 'any' in cond and (not cond['any'] or any(a[0] is None for a in cond['any'])):
                unresolved.append((sid, text))
                cond['any'] = [a for a in cond['any'] if a[0] is not None]
            conds.append(cond)
        sections[sid] = {'all': conds}

    # keys and the challenges that give them (AdventureChallenge prize type 7 = an AdventureScenarioBranchCondition id)
    challenge = {x['prize']['prize_id']: x for x in base['AdventureChallenge'] if x['prize']['type'] == 7}
    for x in base['AdventureChallenge']:
        sections.setdefault(x['section_id'], {'all': []}).setdefault('challenges', []).append(
            {'id': x['id'], 'text': x['text'], 'key': x['prize']['prize_id'] if x['prize']['type'] == 7 else None})
    # Multi-route AdventureChallenges (the server evaluated these; the client master data only carries the section id
    # and Japanese text). Each entry names the scene num played in that section that satisfies the challenge, plus an
    # optional scene that must NOT have been entered (20121: 「ある人」= Emilia at sid=129 opt 0 stays in 52 -> 51,
    # whereas opt 1 enters 7010 IFルート：ロズワール). Single-route challenges need no entry: any clear satisfies them.
    challenge_scenes = {
        10012: {'scene': 16},                      # 1001: ラムと出会う (本編：ラムVer.)
        10192: {'scene': 19},                      # 1010: ユリウスと出会う (本編：ユリウスVer.)
        10194: {'scene': 18},                      # 1010: ミミと出会う (本編：ミミVer.)
        10193: {'scene': 17},                      # 1019: フェリスと出会う (本編：ヴィルヘルムVer.)
        20121: {'scene': 52, 'notScene': 7010},    # 2012: 褒美に「ある人」を選ぶ (欲を優先 -> エミリアたん)
        30211: {'scene': 6030},                    # 3021: オットーに頼る (本編：オットーver.)
        30212: {'scene': 8030},                    # 3021: リカードたちに頼る (本編：リカードver.)
        60422: {'scene': 1030},                    # 6042: エルザの仕事を手伝うことを申し出る (本編：エルザ)
        60424: {'scene': 1030},                    # 6042: エルザと屋敷に向かう (本編：エルザ)
        60423: {'scene': 2040},                    # 6042: フェリスを追いかける (本編：フェリス)
        60425: {'scene': 2040},                    # 6042: フェリスとレムについて話す (本編：フェリス)
        60426: {'scene': 40},                      # 6042: ベアトリスと同じ部屋で休む (本編：ベアトリス)
    }
    keys = {}
    for k in base['AdventureScenarioBranchCondition']:
        src_sec = k['scene_id'] // 10000
        target = None
        mm = re.search(r'「(.+)」の鍵', k.get('key_name', ''))
        if mm:
            cands = [i for i, (sec, x) in scene_of.items() if sec == src_sec and norm(x['name']) == norm(mm[1])]
            # two scenes of that name (3041's 「脱獄の相談相手は……」: 31 on 本編, 32 on 本編：True): the one on a route other
            # than the source scene's, as every other key opens one (2026-11-23); else the first
            src_route = scene_of.get(k['scene_id'], (None, {}))[1].get('route_name')
            cands.sort(key=lambda i: (scene_of[i][1].get('route_name') == src_route, i))
            target = cands[0] if cands else None
        ch = challenge.get(k['id'])
        keys[k['id']] = {'name': k.get('key_name', ''), 'how': k['unlock_condition'], 'type': k['unlock_type'],
                         'source': k['scene_id'], 'section': src_sec, 'target': target,
                         'challenge': ({'id': ch['id'], 'section': ch['section_id'], 'text': ch['text'],
                                        **challenge_scenes.get(ch['id'], {})} if ch else None)}
        # a stat condition (「ノリ 75以上で選択可能」, unlock_type 2): [memory point index, value], met from the player's points
        ms = re.match(r'\s*(知力|知識|勇気|ノリ|魅力)\s*(\d+)以上', k['unlock_condition'] or '')
        if ms:
            keys[k['id']]['stat'] = [{'知力': 0, '知識': 0, '勇気': 1, 'ノリ': 2, '魅力': 3}[ms[1]], int(ms[2])]

    # rebuilt sections: which choice options lead into a key's target scene, and which lines announce a key
    targets = defaultdict(dict)                       # section -> {target scene num: key ids (more than one: any opens)}
    for kid, k in keys.items():
        if k['target'] and k['type'] >= 7:
            targets[k['section']].setdefault(k['target'] % 10000, []).append(kid)
    locks, key_lines = {}, {}
    end_routes = {}                                   # rebuilt section -> routes of the scenes its reachable ENDs are in
    for fname in sorted(f for f in rebuilt if re.fullmatch(r'ch\d+_s\d+\.json', f)):
        sid = int(re.search(r'_s(\d+)', fname)[1])
        lines = json.load(open(os.path.join(A, 'rebuild', 'annotated', fname), encoding='utf-8'))
        by = {x['scenario_id']: x for x in lines}
        num_route = {x['scene_num']: x.get('route_name', '') for sec, x in scene_of.values() if sec == sid}
        # ENDs reachable from the first line: FINISH, or a line looping to itself. The route a path is cleared on is the
        # route of the scene it ends in, or a more specific one it passed (3021's 本編：True scene 31 runs into scene 40,
        # 本編, its END; 3042 asks for 3021 cleared on 本編：True): refine_route, as viewer/src/shell/progress.js endRoute
        todo, reached = [(lines[0]['scenario_id'], '')] if lines else [], set()
        while todo:
            i, spec = todo.pop()
            if (i, spec) in reached or i not in by:
                continue
            reached.add((i, spec))
            spec = refine_route(spec, num_route.get(by[i].get('_src', {}).get('scene')))
            nx = [t for b in by[i]['branch_list'] for t in b.get('transition_list') or []]
            if not nx or all(t.get('next_scenario_label') == 'FINISH' or t['next_scenario_id'] == i for t in nx):
                end_routes.setdefault(sid, set()).add(spec)
            todo += [(t['next_scenario_id'], spec) for t in nx if t.get('next_scenario_label') != 'FINISH']
        for x in lines:
            # an option the recording shows locked ('key' in a choices override; a stat condition names no scene)
            ch = x.get('_src', {}).get('choice') or {}
            for opt, kid in enumerate(ch.get('keys') or []):
                if kid and kid in keys:
                    locks.setdefault(sid, {}).setdefault(x['scenario_id'], {})[opt] = kid
            # an option the build saw locked (minor_choices.py: the lock icon) in the scene a stat key names
            here = x.get('_src', {}).get('scene')
            for opt, lk in enumerate(ch.get('locked') or []):
                stat = [kid for kid, k in keys.items() if k.get('stat') and k['section'] == sid and k['source'] % 10000 == here]
                if lk and len(stat) == 1:
                    locks.setdefault(sid, {}).setdefault(x['scenario_id'], {}).setdefault(opt, stat[0])
            mk = re.search(r'「(.+)」の鍵を入手', x.get('msg_text', ''))
            if mk:   # the key of this section's challenges whose name is closest (the rebuild's OCR may differ by a character)
                cand = [kid for kid, k in keys.items() if k['challenge'] and k['challenge']['section'] == sid]
                best = max(cand, key=lambda kid: difflib.SequenceMatcher(None, keys[kid]['name'], mk[0]).ratio(), default=None)
                if best:
                    key_lines.setdefault(sid, {})[x['scenario_id']] = best
            if len(x['branch_list']) < 2 or sid not in targets:
                continue
            here = x.get('_src', {}).get('scene')
            for opt, b in enumerate(x['branch_list']):
                # follow the option's single path a few lines, past the lines left in the choice's own scene
                n, seen = b['transition_list'][0]['next_scenario_id'], []
                for _ in range(8):
                    y = by.get(n)
                    if not y:
                        break
                    sc = y.get('_src', {}).get('scene')
                    if sc is not None and sc != here and sc not in seen:
                        seen.append(sc)
                    if len(y['branch_list']) != 1 or len(seen) >= 2:
                        break
                    n = y['branch_list'][0]['transition_list'][0]['next_scenario_id']
                # 6061's 「勝利のために」 is two keys, one per challenge, on one option: either opens it
                kids = next((targets[sid][s] for s in seen if s in targets[sid]), [])
                kids = [k for k in kids if keys[k]['source'] % 10000 == here]
                if kids:
                    locks.setdefault(sid, {}).setdefault(x['scenario_id'], {})[opt] = kids[0] if len(kids) == 1 else kids

    # chapters: condition 5 = a main-quest stage cleared (QuestBattleStage, area = the story chapter it follows)
    quest = {}
    p = os.path.join(A, 'server', 'common_GetBaseData', 'type=AdventureSection,key=1.decoded.json')
    if os.path.exists(p):
        for area in json.load(open(p, encoding='utf-8')).get('QuestBattleStage', []):
            for st in area.get('stage_list', []):
                quest[st['id']] = st['name']
    chapters = {}
    for u in base['AdventureChapterUnlockCondition']:
        conds = []
        for c in u['unlock_condition_list']:
            name = quest.get(c['condition_val2'], str(c['condition_val2']))
            conds.append({'quest': name, 'text': f'メインクエスト「{name}」をクリアする',
                          'after': (c['condition_val2'] // 100) % 100})
        chapters[u['chapter_id']] = {'all': conds}
    for s in base.get('AdventureChapterShortcut', []):
        chapters.setdefault(s['chapter_id'], {'all': []})['shortcut'] = {'name': s['name'], 'msg': s['msg']}
    # a condition asking for a rebuilt section cleared on a route none of its reachable ENDs is on can never be met in play
    # mode (a route choice the build lost, a scene tag it got wrong: docs/notes/x4-chapter-pipeline.md, the locks step)
    # (a condition is stuck when every reference it accepts is such a one; an unrebuilt section counts as met)
    stuck = lambda ref, route: route and ref in end_routes and route not in end_routes[ref]
    no_end = sorted({(sid, ref, route) for sid, s in sections.items() for c in s['all'] if c.get('any')
                     and all(stuck(*r) for r in c['any']) for ref, route in c['any']})
    # choice keys of a rebuilt section that lock no option there (the choice or the path into the key's scene is not rebuilt)
    unplaced = sorted(kid for kid, k in keys.items() if k['type'] >= 7 and k['section'] in end_routes
                      and not any(kid in (v if isinstance(v, list) else [v])
                                  for o in locks.get(k['section'], {}).values() for v in o.values()))
    for kid in unplaced:
        keys[kid]['unplaced'] = True
    print(f"progression: {len(sections)} sections ({len(unresolved)} conditions unresolved), {len(keys)} keys, "
          f"{sum(len(v) for v in locks.values())} locked choices, {sum(len(v) for v in key_lines.values())} key lines, "
          f"{len(no_end)} route conditions no END reaches, {len(unplaced)} keys locking nothing")
    for sid, ref, route in no_end:
        print(f'   no END on the route: {sid} asks for {ref} cleared on {route}; its ENDs: {sorted(r or "?" for r in end_routes[ref])}')
    for kid in unplaced:
        print(f"   key locks nothing: {kid} {keys[kid]['name']} (scene {keys[kid]['source']} -> {keys[kid]['target']})")
    for sid, text in unresolved:
        print('   unresolved', sid, text.replace('\n', ' '))
    return {'sections': sections, 'keys': keys, 'locks': locks, 'keyLines': key_lines, 'chapters': chapters}



def merge_event_section(lines_l, lines_r, spec):
    """Merge a split 選択肢左 / 選択肢右 event section pair into one branching section."""
    import copy
    out = copy.deepcopy(lines_l)
    by_l = {x['scenario_id']: x for x in out}
    by_r = {x['scenario_id']: x for x in lines_r}

    def next_id(node):
        bl = node.get('branch_list') or []
        if not bl:
            return None
        tl = bl[0].get('transition_list') or []
        if not tl or tl[0].get('next_scenario_label') == 'FINISH':
            return None
        nid = tl[0].get('next_scenario_id')
        return None if nid == node['scenario_id'] else nid

    for ci, ch in enumerate(spec['choices']):
        p_l = by_l[ch['prompt_L']]
        p_r = by_r[ch['prompt_R']]
        rej_l = ch.get('rejoin_L')
        rej_r = ch.get('rejoin_R')
        l_first = next_id(p_l)
        r_cur = next_id(p_r)
        assert l_first is not None and r_cur is not None, f"Missing branch start in {spec['keep']} choice {ci}"

        # Collect R's divergent linear chain strictly between prompt_R and rejoin_R (or to end)
        r_chain, seen = [], set()
        while r_cur is not None and r_cur != rej_r and r_cur not in seen:
            seen.add(r_cur)
            node = by_r[r_cur]
            r_chain.append(node)
            r_cur = next_id(node)
        assert r_chain, f"Empty R branch in {spec['keep']} choice {ci}"

        # Remap R branch scenario_ids into collision-free block (100000 * (ci + 1) + orig_id)
        offset = (ci + 1) * 100000
        id_map = {n['scenario_id']: n['scenario_id'] + offset for n in r_chain}
        new_r = []
        for idx_n, orig in enumerate(r_chain):
            cp = copy.deepcopy(orig)
            old_id = cp['scenario_id']
            new_id = id_map[old_id]
            cp['scenario_id'] = new_id
            if isinstance(cp.get('uniq_id'), int):
                cp['uniq_id'] = (cp['uniq_id'] // 1000000) * 1000000 + new_id
            is_last_r = (idx_n == len(r_chain) - 1)
            if is_last_r:
                target_id = rej_l if rej_l is not None else new_id
                target_label = '' if rej_l is not None else 'FINISH'
            else:
                target_id = id_map[r_chain[idx_n + 1]['scenario_id']]
                target_label = ''
            cp['branch_list'] = [{
                'uniq_id': 0, 'branch_id': 0, 'gain_points': [0, 0, 0, 0],
                'quote_voice': '', 'type': 0, 'msg_quote': '', 'msg_quote_subject': '',
                'transition_list': [{'uniq_id': new_id, 'transition_id': 0,
                                     'next_scenario_id': target_id, 'next_scenario_label': target_label}]
            }]
            if is_last_r and rej_l is None and ch['right'].get('next_section'):
                cp.setdefault('_src', {})['next_section'] = ch['right']['next_section']
            new_r.append(cp)

        # If choice diverges to section end and specifies next_section for Left, tag L's terminal line
        if rej_l is None and ch['left'].get('next_section'):
            cur, l_seen, last_l = l_first, set(), None
            while cur is not None and cur not in l_seen and cur in by_l:
                l_seen.add(cur)
                last_l = by_l[cur]
                cur = next_id(last_l)
            if last_l is not None:
                last_l.setdefault('_src', {})['next_section'] = ch['left']['next_section']

        # Build the 2-option branch_list on prompt_L (preserving any existing metadata)
        old_bl = p_l.get('branch_list') or []
        def make_br(idx_b, meta, target):
            base_b = copy.deepcopy(old_bl[idx_b]) if idx_b < len(old_bl) else {
                'uniq_id': 0, 'branch_id': 0, 'gain_points': [0, 0, 0, 0],
                'quote_voice': '', 'type': 0,
            }
            base_b['msg_quote_subject'] = meta['subject']
            base_b['msg_quote'] = meta['quote']
            base_b['transition_list'] = [{
                'uniq_id': p_l['scenario_id'], 'transition_id': idx_b,
                'next_scenario_id': target, 'next_scenario_label': ''
            }]
            return base_b

        p_l['branch_list'] = [
            make_br(0, ch['left'], l_first),
            make_br(1, ch['right'], id_map[r_chain[0]['scenario_id']]),
        ]
        if ch.get('junction'):
            cmds = list(p_l.get('command') or ['', '', ''])
            while len(cmds) < 3:
                cmds.append('')
            if not any('setjunction' in (c or '').lower() for c in cmds):
                cmds[2] = f"{cmds[2]}<br>setjunction" if cmds[2] else 'setjunction'
            p_l['command'] = cmds

        out.extend(new_r)
        for cp in new_r:
            by_l[cp['scenario_id']] = cp
    return out


def main():
    os.makedirs(os.path.join(OUT, 'scenario'), exist_ok=True)
    os.makedirs(os.path.join(OUT, 'reference'), exist_ok=True)
    base = json.load(open(os.path.join(A, 'server', 'common_GetBaseData', 'type=Adv,key=0.decoded.json'), encoding='utf-8'))
    master = {s['id']: s for ch in base['AdventureSection'] for s in ch['section_list']}
    scenes = {s['section_id']: s['scene_list'] for s in base['AdventureScene']}
    chapters = json.load(open(os.path.join(A, 'server', 'AdventureChapterListView', 'all.json'), encoding='utf-8'))['chapter_list']
    rebuilt = {os.path.basename(p) for p in glob.glob(os.path.join(A, 'rebuild', 'annotated', 'ch*_s*.json'))}
    ev_merges_path = os.path.join(ROOT, 'analysis', 'overrides', 'event_merges.json')
    ev_cfg = json.load(open(ev_merges_path, encoding='utf-8')) if os.path.exists(ev_merges_path) else {}
    merge_keep = {m['keep']: m for m in ev_cfg.get('merges', [])}
    merge_drop = {m['drop']: m for m in ev_cfg.get('merges', [])}
    ev_layouts = {int(k): {int(sk): sv for sk, sv in v.items()} for k, v in ev_cfg.get('layouts', {}).items()}
    # chapters the story menu offers from the server data as it is (2026-11-19): 新章4 was never released; its 28
    # sections hold the notice and the synopsis the game data kept, on a black screen. `rebuilt` stays false (the
    # detection tools read only rebuilt sections); `playable` puts them in the menu
    server_playable = {9}
    # reference timelines: what each recording showed, line by line (loaded before index so event chapters get full titles)
    titles = {}
    for line in open(os.path.join(A, 'playlist.txt'), encoding='utf-8'):
        parts = line.strip().split('|')
        if len(parts) == 4 and parts[0].isdigit():
            titles[f'{int(parts[0]):02d}_{parts[1]}'] = {'youtube': parts[1], 'title': parts[3], 'duration': parts[2]}
    # straightbet8095 recordings (sb_<id>, analysis/scripts/normalize_recording.py): chapter 1's playlist_sb.txt and
    # every later chapter's playlist_sb_ch<N>.txt (2026-11-19: chapter 2 on), those read so far; recordings of
    # chapters not yet published only add timelines, which nothing reads until their sections are rebuilt
    # the story channel's (st_<id>, playlist_st_ch<N>.txt) are those of the chapters straightbet has no video of (2026-11-24)
    for pl in [os.path.join(A, 'playlist_sb.txt')] + sorted(glob.glob(os.path.join(A, 'playlist_s[bt]_ch*.txt'))):
        pre = 'st' if os.path.basename(pl).startswith('playlist_st_') else 'sb'
        for line in open(pl, encoding='utf-8'):
            parts = line.strip().split('|')
            if len(parts) == 3 and os.path.exists(os.path.join(A, 'ocr_units', f'{pre}_{parts[0]}.json')):
                titles.setdefault(f'{pre}_{parts[0]}', {'youtube': parts[0], 'title': parts[2], 'duration': parts[1]})

    event_prefix_res = [
        re.compile(r'^リゼロス[\s　]+'),
        re.compile(r'^イベントストーリー[\s　]+'),
        re.compile(r'^(?:リゼロスサマーパーティ！|ショートストーリー|追憶郷クエスト|ドキドキ遊園地デート!!|'
                   r'ドキドキ☆ホロゥパニック！|リゼロス[・\s　]*ショコラパラダイス！|'
                   r'勇者エミリア[\s　]*空と夢と希望の大地|勇者エミリア[\s　]*集いし仲間たち|'
                   r'剣聖と決戦！？リゼロス大球宴！|チュートリアル|超越再現)[\s　]+'),
        re.compile(r'^(?:勇者エミリア|ストーリー)[\s　]+'),
    ]

    def clean_event_title(raw):
        s = (raw or '').strip()
        for rx in event_prefix_res:
            s = rx.sub('', s)
        return re.sub(r'　[\s　]*|[\s　]*　', '　', s).strip()

    def event_sort_key(ch_id, title, sid):
        lr = 1 if '選択肢左' in title else (2 if '選択肢右' in title else 0)
        dot_m = re.search(r'[・〈\(](\d+)[〉\)]?(?:$|　|\s)', title)
        dot_part = int(dot_m[1]) if dot_m else 0
        if ch_id == 911:
            dm = re.search(r'(\d{4})年(\d{1,2})月', title)
            if dm:
                part = 1 if '前編' in title else (2 if '後編' in title else dot_part)
                cat = title.split('　')[1] if '　' in title else ''
                return (0, int(dm[1]), int(dm[2]), cat, part, lr, title, sid)
            return (1, 0, 0, '', 0, lr, title, sid)
        if ch_id == 912:
            sm = re.search(r'(\d+)-(\d+)', title)
            if sm:
                return (0, int(sm[1]), int(sm[2]), dot_part, lr, title, sid)
            return (1, 0, 0, 0, lr, title, sid)
        if ch_id == 919:
            return (0, lr, title, sid)
        em = re.match(r'^第(\d+)話([A-Za-z])?(?:-(\d+))?', title)
        if em:
            return (0, int(em[1]), (em[2] or '').upper(), int(em[3]) if em[3] else 0, dot_part, lr, title, sid)
        if title.startswith('幕間'):
            return (1, 0, '', 0, dot_part, lr, title, sid)
        return (2, 0, '', 0, dot_part, lr, title, sid)

    index = []
    for ch in chapters:
        lst = json.load(open(os.path.join(A, 'server', 'AdventureSectionListView', f"chapter_id={ch['id']}.json"),
                             encoding='utf-8'))['section_list']
        secs = []
        for s in lst:
            sid = s['section_id']
            fname = f"ch{ch['id']:03d}_s{sid}.json"
            src = os.path.join(A, 'rebuild', 'annotated', fname) if fname in rebuilt else os.path.join(A, 'scenario', fname)
            if not os.path.exists(src):
                continue
            out_sc = os.path.join(OUT, 'scenario', fname)
            if sid in merge_drop:
                if os.path.exists(out_sc):
                    os.remove(out_sc)
                continue
            if sid in merge_keep:
                mspec = merge_keep[sid]
                drop_fname = f"ch{ch['id']:03d}_s{mspec['drop']}.json"
                drop_src = os.path.join(A, 'rebuild', 'annotated', drop_fname)
                lines_l = json.load(open(src, encoding='utf-8'))
                lines_r = json.load(open(drop_src, encoding='utf-8'))
                merged_lines = merge_event_section(lines_l, lines_r, mspec)
                write_json(out_sc, merged_lines, indent=2)
            else:
                shutil.copy2(src, out_sc)
            vid = src.replace('.json', '.videos.json')
            if os.path.exists(vid):
                shutil.copy2(vid, os.path.join(OUT, 'scenario', os.path.basename(vid)))
            m = master.get(sid, {})
            name = m.get('name', '')
            summary = m.get('summary', '')
            if ch['id'] >= 900:
                if sid in merge_keep and merge_keep[sid].get('title'):
                    name = merge_keep[sid]['title']
                    summary = name
                else:
                    lines = json.load(open(src, encoding='utf-8'))
                    rec_vid = next((ln.get('_src', {}).get('video') for ln in lines if ln.get('_src', {}).get('video')), '')
                    full_title = clean_event_title(titles.get(rec_vid, {}).get('title') or name)
                    if full_title:
                        name = full_title
                        if not summary:
                            summary = full_title
            # the chart (ScrollViewSections): grid cell sec_pos_x / sec_pos_y, root, chapter END, IF route (cell prefab 02)
            secs.append({'id': sid, 'file': fname, 'name': name, 'route': m.get('route_name', ''),
                         'summary': summary, 'next': m.get('next_section_id', []),
                         'rebuilt': fname in rebuilt, 'playable': fname in rebuilt or ch['id'] in server_playable,
                         'videos': os.path.exists(vid),
                         'pos': [m.get('sec_pos_x', 0), m.get('sec_pos_y', 0)], 'root': bool(m.get('is_root')),
                         'end': bool(m.get('is_end')), 'if': m.get('route_type') == 1,
                         'scenes': [{'num': x['scene_num'], 'name': x['name'], 'anime': bool(x.get('is_anime')),
                                     'id': x['id'], 'route': x.get('route_name', ''), 'end': bool(x.get('is_end'))}
                                    for x in scenes.get(sid, [])]})
        if ch['id'] >= 900 and secs:
            # Event sections were originally ingested in alphabetical YouTube-ID order; sort them in true story /
            # stage / chronological order and update root, end, next, and branching grid coordinates to match.
            secs.sort(key=lambda sec: event_sort_key(ch['id'], sec['name'], sec['id']))
            layout = ev_layouts.get(ch['id'])
            if layout:
                for sec in secs:
                    cfg = layout.get(sec['id'], {})
                    sec['pos'] = cfg.get('pos', [0, 0])
                    sec['next'] = cfg.get('next', [])
                    sec['root'] = bool(cfg.get('root', False))
                    sec['end'] = bool(cfg.get('end', False))
                    if cfg.get('route'):
                        sec['route'] = cfg['route']
                secs.sort(key=lambda sec: (sec['pos'][1], sec['pos'][0], sec['id']))
            else:
                for i, sec in enumerate(secs):
                    sec['root'] = (i == 0)
                    sec['end'] = (i == len(secs) - 1)
                    sec['next'] = [secs[i + 1]['id']] if i + 1 < len(secs) else []
        index.append({'id': ch['id'], 'name': ch['name'], 'title': ch['title'], 'sections': secs})
    # calibration sections (make_calibration.py), with _src pointing at real-client captures where one has been
    # converted (client_reference.py): chapter 99, compared like any rebuilt section (compare=9901)
    cal = []
    for p in sorted(glob.glob(os.path.join(A, 'calibration', 'cal_*.json'))):
        ann = os.path.join(A, 'calibration', 'annotated', os.path.basename(p))
        src = ann if os.path.exists(ann) else p
        lines = json.load(open(src, encoding='utf-8'))
        fname = os.path.basename(p)
        shutil.copy2(src, os.path.join(OUT, 'scenario', fname))
        cal.append({'id': lines[0]['uniq_id'] // 10**8, 'file': fname, 'name': fname[4:-5], 'route': 'calibration',
                    'summary': '', 'next': [], 'rebuilt': os.path.exists(ann), 'videos': False,
                    'scenes': [{'num': 1, 'name': fname[4:-5], 'anime': False}]})
    if cal:
        index.append({'id': 99, 'name': 'calibration', 'title': 'calibration', 'sections': cal})
    write_json(os.path.join(OUT, 'index.json'), index, indent=1)
    write_json(os.path.join(OUT, 'progression.json'), progression(base, rebuilt), indent=1)

    # speaker name -> Live2D character id, from the game's own speaker tags: each server
    # line flags its speaking cast slot in talk_chara ("0\n1": the second of two), set on
    # ~6,800 lines of the original server data (the rebuilt copies lose it). A name maps
    # to the model it is flagged on, when the flags agree. Names the server never flags
    # (descriptions used before a character is introduced: 猫耳の少女) are learned from
    # the recordings: who is on screen when they speak (analysis/scripts/learn_speakers.py
    # -> archive/detect/speakers_learned.json). Co-occurrence with cast lists, used before
    # 2026-11-04, mapped エルザ, ユリウス and フェリス to nothing and 金髪の少女 to Ram.
    from collections import Counter, defaultdict
    flagged = defaultdict(Counter)
    for p in glob.glob(os.path.join(A, 'backup', 'scenario_20261028', 'ch*_s*.json')):
        for x in json.load(open(p, encoding='utf-8')):
            cast = [c.strip() for c in x.get('character', '').split('\n')]
            talk = x.get('talk_chara', '').split('\n')
            if not x.get('msg_character') or len(cast) != len(talk):
                continue
            on = [c for c, t in zip(cast, talk) if t.strip() == '1' and c]
            if len(on) == 1:
                flagged[x['msg_character']][on[0]] += 1
    speakers = {}
    for name, c in flagged.items():
        best, n = c.most_common(1)[0]
        if n >= 2 and n >= 0.6 * sum(c.values()):
            speakers[name] = best
    learned = os.path.join(A, 'detect', 'speakers_learned.json')
    if os.path.exists(learned):
        for name, v in json.load(open(learned, encoding='utf-8')).items():
            speakers.setdefault(name, v['id'])
    write_json(os.path.join(OUT, 'speakers.json'), speakers, indent=1)

    # reference timelines: what each recording showed, line by line (titles loaded above)
    cards = {}
    for f in ['scene_cards.json', 'scene_cards_sb.json'] + sorted(os.path.basename(p) for p in glob.glob(os.path.join(A, 'scene_cards_s[bt]_ch*.json'))):
        if os.path.exists(os.path.join(A, f)):
            cards.update(json.load(open(os.path.join(A, f), encoding='utf-8')))
    # the bubbles the reader missed and read_hidden_lines.py read (2026-11-29, docs/notes/line-gaps.md): their run is
    # their span, so the frame store stores their moments and the matchers end them where the bubble ends
    hidden = collections.defaultdict(list)
    hp = os.path.join(A, 'detect', 'hidden_lines.json')
    if os.path.exists(hp):
        for k, e in json.load(open(hp, encoding='utf-8'))['lines'].items():
            if e.get('apply') and not e.get('unit'):
                hidden[k.split('|')[0]].append({'start': e['start'], 'end': e['end'], 'name': e['speaker'], 'text': e['text'],
                                                'box': [0, 0], 'extras': ['hidden line']})
    for v in titles:
        units = json.load(open(os.path.join(A, 'ocr_units', v + '.json'), encoding='utf-8'))
        if hidden.get(v):
            units = sorted(units + hidden[v], key=lambda u: u['start'])
        write_json(os.path.join(OUT, 'reference', v + '.json'),
                   {'video': v, 'cards': cards.get(v, []),
                    'lines': [{'t': u['start'], 'end': u['end'], 'name': u['name'], 'text': u['text'], 'box': u['box'],
                               'extras': u['extras']} for u in units]})
    for p in glob.glob(os.path.join(A, 'calibration', 'reference', 'cl_*.json')):     # client captures
        shutil.copy2(p, os.path.join(OUT, 'reference', os.path.basename(p)))
        v = os.path.basename(p)[:-5]
        titles[v] = {'youtube': '', 'title': f'real client capture {v[3:]}', 'duration': ''}
    json.dump(titles, open(os.path.join(OUT, 'recordings.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(sum(len(c['sections']) for c in index), 'sections;', len(titles), 'recordings')
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'analysis', 'scripts'))
    __import__('pipeline').stamp('viewer data')


if __name__ == '__main__':
    main()
