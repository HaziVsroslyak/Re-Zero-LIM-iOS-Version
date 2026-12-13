"""Who says each part of a pair card's home line (docs/notes/launcher.md, pair homes).

The client got the speaker of each part from the server (HttpRequest.Home.CharaAction: a motion per part with its
position, left or right), which was never cached. What is local: the parts themselves (extract_home_voices.py decodes
<bank>__<cue>_1, _2 from the pair banks) and, for every character of a pair, many clips said by that character alone
(the single cards' home banks). So each part is given to the voice it sounds like:

  1. features: the mean and spread of 19 MFCCs over a clip's louder frames (numpy only; 25 ms frames, 40 mel bands up to
     8 kHz, so 32 and 48 kHz clips compare)
  2. per pair, a two-class linear discriminant (pooled covariance with shrinkage) fitted on the two characters' single
     clips, checked first by holding out one bank at a time (each card's bank is a separate recording session)
  3. each part gets the nearer class; a part whose margin is small is flagged for a listen

Writes archive/voice/vo_sim_home/pair_speakers.json: {clip: {who: 0 | 1, margin}} plus a per-pair report. A detector,
not the client's data: hand corrections go in home_voice_fixes.json `speakers` ({clip: 0 | 1}), which wins.
usage: pair_speakers.py
"""
import glob, json, os, re, sys, wave
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
WAVS = os.path.join(ROOT, 'archive', 'voice', 'vo_sim_home')
OUT = os.path.join(WAVS, 'pair_speakers.json')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_home_voices import pair_banks, family   # noqa: E402

N_MEL, N_MFCC, FMAX = 40, 20, 8000


def mel_bank(sr, nfft):
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = inv(np.linspace(mel(60), mel(FMAX), N_MEL + 2))
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((N_MEL, nfft // 2 + 1))
    for i in range(N_MEL):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        fb[i, a:b] = (np.arange(a, b) - a) / max(1, b - a)
        fb[i, b:c] = (c - np.arange(b, c)) / max(1, c - b)
    return fb


_dct = np.cos(np.pi / N_MEL * (np.arange(N_MEL) + 0.5)[None, :] * np.arange(N_MFCC)[:, None])
_banks = {}


def features(path):
    with wave.open(path) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    n, hop = int(sr * 0.025), int(sr * 0.010)
    nfft = 1 << (n - 1).bit_length()
    if len(x) < n * 4:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hamming(n)
    power = np.abs(np.fft.rfft(frames, nfft)) ** 2
    fb = _banks.setdefault((sr, nfft), mel_bank(sr, nfft))
    logmel = np.log(power @ fb.T + 1e-10)
    energy = logmel.max(axis=1)
    loud = logmel[energy > np.percentile(energy, 40)]          # the voiced, louder part of the clip
    if len(loud) < 10:
        return None
    c = loud @ _dct.T
    c = c[:, 1:]                                               # c0 (loudness) dropped
    return np.concatenate([c.mean(0), c.std(0)])


def fit(X, y):
    mu = [X[y == k].mean(0) for k in (0, 1)]
    S = sum(np.cov(X[y == k].T) * (np.sum(y == k) - 1) for k in (0, 1)) / (len(X) - 2)
    S = 0.8 * S + 0.2 * np.diag(np.diag(S))                    # shrinkage: few clips, many dimensions
    w = np.linalg.solve(S, mu[1] - mu[0])
    b = -w @ (mu[0] + mu[1]) / 2
    s = np.std(X @ w + b)
    return lambda Z: (Z @ w + b) / s                           # > 0: class 1; the size is the margin in spreads


def main():
    pairs = pair_banks()
    cache = {}
    feat = lambda p: cache.setdefault(p, features(p))
    out, report = {}, {}
    for pid, (bank, models) in pairs.items():
        fams = [family(m) for m in models]
        refs = []                                              # (bank, class, features)
        for k, fam in enumerate(fams):
            for p in glob.glob(os.path.join(WAVS, f'{fam}[0-9]*__home_*.wav')):
                if re.search(r'_\d$', p[:-4]):
                    continue
                f = feat(p)
                if f is not None:
                    refs.append((os.path.basename(p).split('__')[0], k, f))
        X = np.array([r[2] for r in refs]); y = np.array([r[1] for r in refs]); B = [r[0] for r in refs]
        # held out a bank (one card's recording session) at a time
        right = total = 0
        for hb in sorted(set(B)):
            tr = np.array([b != hb for b in B])
            if len(set(y[tr])) < 2:
                continue
            clf = fit(X[tr], y[tr])
            pred = (clf(X[~tr]) > 0).astype(int)
            right += int(np.sum(pred == y[~tr])); total += int(np.sum(~tr))
        clf = fit(X, y)
        parts = sorted(glob.glob(os.path.join(WAVS, f'{bank}__home_*_[0-9].wav')))
        res = {}
        for p in parts:
            f = feat(p)
            if f is None:
                continue
            z = float(clf(f[None])[0])
            res[os.path.basename(p)[:-4]] = {'who': int(z > 0), 'z': round(z, 2), 'margin': round(abs(z), 2)}
        # A two-part line is said in turn (PairVoiceControl: one part each): the order is the one the two scores favour
        # together (z2 - z1 > 0: left first). Read against the transcripts (2026-11-19), every one of the 63 lines is
        # in turn; scored part by part, 5 of エミリア＆レム's 21 came out as Rem twice, each a low-margin part said by Emilia.
        lines = {}
        for k in res:
            lines.setdefault(k.rsplit('_', 1)[0], []).append(k)
        for ks in lines.values():
            if len(ks) == 2:
                ks.sort()
                first = 0 if res[ks[1]]['z'] - res[ks[0]]['z'] > 0 else 1
                res[ks[0]]['who'], res[ks[1]]['who'] = first, 1 - first
                for k in ks:
                    res[k]['margin'] = round(abs(res[ks[1]]['z'] - res[ks[0]]['z']) / 2, 2)
        out.update(res)
        # sanity: the parts of one line should mostly alternate speakers
        lines = {}
        for k, v in res.items():
            lines.setdefault(k.rsplit('_', 1)[0], []).append(v['who'])
        alt = sum(1 for ws in lines.values() if len(set(ws)) > 1)
        first = [ws[0] for ws in lines.values()]
        report[pid] = {'models': models, 'refs': {fams[k]: int(np.sum(y == k)) for k in (0, 1)},
                       'held_out_accuracy': round(right / max(1, total), 3), 'parts': len(res),
                       'who_histogram': [sum(1 for v in res.values() if v['who'] == k) for k in (0, 1)],
                       'lines_with_both': f'{alt}/{len(lines)}', 'first_part_left': f'{first.count(0)}/{len(first)}',
                       'low_margin': sorted(k for k, v in res.items() if v['margin'] < 1.0)}
    json.dump(out, open(OUT, 'w', encoding='utf-8'), indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
