"""The client's motion graph per Live2D model, for the viewer (V3, 2026-11-16).

Each ac_<id>.prefab holds an AnimatorController (subaru01: AC_subaru01_ver2, 10 layers). Layer 0 'motion' plays the
scenario's act motions: its default state is the idle loop (act_normal_w); every act is entered from Any State with a fixed
crossfade (0.25 s); an act leaves at an exit time (0.9) with a short blend (0.1 s) for the state the controller names. That
is usually act_<x>_w, but not always: subaru01's act_unazuku and act_tameiki return to act_normal_w, act_tameiki02 and
act_unazuku02 go to act_ikaru_w. The viewer took the next state from the name (+ "_w"), so a nod kept nodding (cal_cont K07).

Reads the prefabs in place (no files written next to them).

usage: extract_motion_graph.py <assets dir> <viewer live2d dir>   -> <viewer live2d dir>/motion_graph.json
       {"<id>": {"controller": name, "default": state, "any_fade": s, "next": {state: [dest, exit_time, duration]}}}
"""
import collections, json, os, sys

import UnityPy


def layer_graph(ctl, tos, idx):
    if idx >= len(ctl['m_LayerArray']):
        return None
    layer = ctl['m_LayerArray'][idx]
    layer = layer.get('data', layer)
    sm_idx = layer['m_StateMachineIndex']
    if sm_idx < 0 or sm_idx >= len(ctl['m_StateMachineArray']):
        return None
    sm = ctl['m_StateMachineArray'][sm_idx]
    sm = sm.get('data', sm)
    states = [s.get('data', s) for s in sm['m_StateConstantArray']]
    names = [tos.get(s['m_NameID'], str(s['m_NameID'])) for s in states]
    nxt = {}
    for n, s in zip(names, states):
        for tr in s['m_TransitionConstantArray'][:1]:
            tr = tr.get('data', tr)
            d = tr['m_DestinationState']
            if d < len(names):
                nxt[n] = [names[d], round(tr['m_ExitTime'], 3), round(tr['m_TransitionDuration'], 3)]
    fades = collections.Counter(round((tr.get('data', tr))['m_TransitionDuration'], 3)
                                for tr in sm['m_AnyStateTransitionConstantArray'])
    return names[sm['m_DefaultState']] if names else None, fades.most_common(1)[0][0] if fades else 0.25, nxt


def graph(path):
    env = UnityPy.load(path)
    o = next((o for o in env.objects if o.type.name == 'AnimatorController'), None)
    if o is None:
        return None
    t = o.read_typetree()
    tos = dict(t['m_TOS'])
    ctl = t['m_Controller']
    base = layer_graph(ctl, tos, 0)
    if not base:
        return None
    default, any_fade, nxt = base
    face = layer_graph(ctl, tos, 1)
    res = {'controller': t['m_Name'], 'default': default, 'any_fade': any_fade, 'next': nxt}
    if face:
        res['face_next'] = face[2]
    return res


def main():
    assets, l2d = sys.argv[1:3]
    out, hist = {}, collections.Counter()
    for cid in sorted(d for d in os.listdir(l2d) if os.path.isdir(os.path.join(l2d, d))):
        p = os.path.join(assets, f'ac_{cid}.prefab')
        if not os.path.exists(p):
            hist['no prefab'] += 1
            continue
        g = graph(p)
        if not g:
            hist['no controller'] += 1
            continue
        out[cid] = g
        hist['read'] += 1
        hist['default ' + str(g['default'])] += 1
        hist[f'any_fade {g["any_fade"]}'] += 1
        hist['exits not to own _w'] += sum(1 for k, v in g['next'].items() if v[0] != k + '_w')
    json.dump(out, open(os.path.join(l2d, 'motion_graph.json'), 'w', encoding='utf-8'), indent=0)
    print(dict(hist))


if __name__ == '__main__':
    main()
