"""P2（アイドルの待ちの自動延長）の効果の見込みを、journal の写しの上で再現する（読むだけ）。
使い方: python3 simulate_p2.py rec/web.journal [基本の待ち(分)=30] [上限(分)=90]

再現のしかた: アイドル解放（`idle ... unloaded`）と、その後の同じモデルの載せ替え（`載せ替え: なし → モデル`）の組から、
解放→読み直しの間隔 g を作る。解放の時点で「直近の解放が続けて 15 分以内に読み直されていた回数」(streak) が 2 以上なら
待ちを 2 倍（3 以上は 3 倍・上限つき）に伸ばしたものとして、解放が Δ = 伸ばした分だけ遅れると見なす。
g < Δ なら読み直しは起きない（載ったまま使われる）。g >= Δ なら、解放が Δ 遅れるだけで読み直しは起きる（間隔は g - Δ）。
解放が遅れた分の「載せたまま余計に待つ時間」も数える。本番の実際の使われ方の再現ではなく、同じ並びに規則を当てた見込み。"""
import re, sys, datetime, statistics as st, collections

T = lambda s: datetime.datetime.fromisoformat(s).timestamp()
rx = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\+09:00 \S+ \S+ (.*)$')
base = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0
cap = float(sys.argv[3]) if len(sys.argv) > 3 else 90.0
unl, swaps = [], []
for line in open(sys.argv[1], errors='replace'):
    m = rx.match(line)
    if not m:
        continue
    ts, rest = T(m.group(1)), m.group(2)
    mm = re.search(r'idle (\S+) (?:model|instance) unloaded: (\S+)', rest)
    if mm and not mm[2].startswith('embed'):
        unl.append((ts, mm[2])); continue
    mm = re.search(r'swap_scheduler: 載せ替え: (\S+) → (\S+?)（.*?）([\d.]+) 秒', rest)
    if mm:
        swaps.append((ts, mm[2], float(mm[3])))
unl.sort(); swaps.sort()
rows = []                       # (model, 解放の時刻, 読み直しまでの秒 or None, 読み直しの所要秒)
for i, (t, model) in enumerate(unl):
    nxt = next(((t2 - s2, s2) for t2, m2, s2 in swaps if m2 == model and t2 - s2 > t), None)
    rows.append((model, t, (nxt[0] - t) if nxt else None, nxt[1] if nxt else 0.0))
before = [r for r in rows if r[2] is not None and r[2] <= 1800]
print(f'解放 {len(rows)} 回 / 30 分以内の読み直し {len(before)} 回・{sum(r[3] for r in before)/60:.1f} 分（今のまま）')
hist = collections.defaultdict(list)       # モデル -> 直近の解放の「15 分以内に読み直されたか」
avoided = 0; saved_s = 0.0; extra_hold_s = 0.0; extended = 0
for model, t, g, sec in rows:
    h = hist[model]
    streak = 0
    for quick in reversed(h):
        if quick: streak += 1
        else: break
    wait = base
    if streak >= 2:
        wait = max(base, min(cap, base * (2 if streak == 2 else 3)))
    delta = (wait - base) * 60
    if delta > 0:
        extended += 1
    if g is not None and g <= 1800 and delta > g:
        avoided += 1; saved_s += sec; extra_hold_s += g          # 読み直しが消える。その間は載せたまま
        h.append(True)                                          # 使われ続けたので連続は保たれる
        continue
    if delta > 0:
        extra_hold_s += delta                                   # 解放が遅れただけ
    h.append(g is not None and (g - delta) <= 900)
print(f'待ちを伸ばした解放 {extended} 回 → 消える読み直し {avoided} 回・{saved_s/60:.1f} 分')
print(f'載せたまま余計に待つ時間の合計 {extra_hold_s/3600:.1f} 時間（待機の電力 約 13 W として {extra_hold_s/3600*13:.0f} Wh）')
