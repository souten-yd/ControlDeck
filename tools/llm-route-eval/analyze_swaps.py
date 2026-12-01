"""journal の写しから、載せ替え・アイドル解放・補助モデルの停止・失敗を数える（読むだけ）。
使い方: python3 analyze_swaps.py rec/web.journal"""
import re,sys,collections,datetime,statistics as st
T=lambda s: datetime.datetime.fromisoformat(s).timestamp()
ev=[]
rx=re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\+09:00 \S+ \S+ (.*)$')
embed_calls=[];chat_by_port=collections.defaultdict(list)
for line in open(sys.argv[1],errors='replace'):
    m=rx.match(line)
    if not m: continue
    ts,rest=T(m.group(1)),m.group(2)
    if 'HTTP Request: POST http://127.0.0.1:8094/v1/embeddings' in rest: embed_calls.append(ts);continue
    mm=re.search(r'HTTP Request: POST http://127.0.0.1:(\d+)/v1/chat/completions "HTTP/1.[01] 200',rest)
    if mm: chat_by_port[int(mm.group(1))].append(ts);continue
    if 'httpx' in rest: continue
    mm=re.search(r'swap_scheduler: 載せ替え: (\S+) → (\S+?)（待ち (\d+) 件・最長 (\d+) 秒・載せ替え見込み (\d+) 秒（(\S+?)）・点数 [\d.]+）([\d.]+) 秒・待っていた要求 (\d+) 件',rest)
    if mm: ev.append((ts,'swap',dict(src=mm[1],dst=mm[2],waiting=int(mm[3]),oldest=int(mm[4]),est=int(mm[5]),how=mm[6],sec=float(mm[7]),served=int(mm[8]))));continue
    mm=re.search(r'swap_scheduler: 載せ替えに失敗: (\S+) → (\S+?)（.*?）([\d.]+) 秒・待ち (\d+) 件・理由=(.*)$',rest)
    if mm: ev.append((ts,'swap_fail',dict(src=mm[1],dst=mm[2],sec=float(mm[3]),waiting=int(mm[4]),reason=mm[5][:120])));continue
    mm=re.search(r'切り替え待ちの要求に 503 を返します: model=(\S+) 理由=(.*)$',rest)
    if mm: ev.append((ts,'r503',dict(dst=mm[1],reason=re.sub(r'\d+','N',mm[2])[:110])));continue
    mm=re.search(r'idle (\S+) (?:model|instance) unloaded: (\S+)',rest)
    if mm: ev.append((ts,'idle_unload',dict(rt=mm[1],model=mm[2])));continue
    mm=re.search(r'LLM を載せる前に GPU の補助を止めました: (.*)$',rest)
    if mm: ev.append((ts,'aux_stop',dict(models=mm[1])));continue
    mm=re.search(r'lease が (\d+)s で返らなかった',rest)
    if mm: ev.append((ts,'aux_lease_timeout',dict(sec=int(mm[1]))));continue
    if '解放を見送りました' in rest: ev.append((ts,'release_skipped',{}));continue
    if 'のために GPU を貸しました' in rest: ev.append((ts,'lend',dict(t=rest[-60:])));continue
    if '載せ直しました' in rest: ev.append((ts,'restore',{}));continue
    if 'SIGTERM を受け取りました' in rest: ev.append((ts,'restart',{}));continue
ev.sort(key=lambda e:e[0])
days=(ev[-1][0]-ev[0][0])/86400
print(f'期間 {days:.1f} 日, 事象 {len(ev)} 件')
c=collections.Counter(k for _,k,_ in ev);print(dict(c))
sw=[d for _,k,d in ev if k=='swap']
cold=[d for d in sw if d['src']=='なし'];real=[d for d in sw if d['src']!='なし']
def summ(name,xs):
    if not xs: print(name,'0 件');return
    s=[d['sec'] for d in xs]
    print(f"{name}: {len(xs)} 件 合計 {sum(s)/60:.1f} 分 中央 {st.median(s):.0f} 秒 最大 {max(s):.0f} 秒 / 待たせた要求 {sum(d['served'] for d in xs)} 件 / 待ちの最長の中央 {st.median([d['oldest'] for d in xs]):.0f} 秒 最大 {max(d['oldest'] for d in xs)} 秒")
summ('空の状態からの読み込み（なし→X）',cold);summ('別モデルへの載せ替え（X→Y）',real)
by=collections.defaultdict(list)
for d in sw: by[d['dst']].append(d['sec'])
for k,v in by.items(): print(f'  載せる先 {k}: {len(v)} 回 中央 {st.median(v):.0f} 秒 最小 {min(v):.0f} 最大 {max(v):.0f}')
est=[(d['est'],d['sec']) for d in sw]
print('見込みと実測の差（絶対値の中央）: %.0f 秒, 見込み 60 秒（既定値）のまま: %d/%d'%(st.median([abs(a-b) for a,b in est]),sum(1 for a,_ in est if a==60),len(est)))
print('== 失敗');f=[d for _,k,d in ev if k=='swap_fail']
print(len(f),'件 合計待ち %.1f 分'%(sum(d['sec'] for d in f)/60));print(collections.Counter(re.sub(r'\d+','N',d['reason'])[:90] for d in f).most_common(8))
print('503:',collections.Counter(d['reason'][:100] for _,k,d in ev if k=='r503').most_common(8))
print('503 の日別:',collections.Counter(datetime.datetime.fromtimestamp(t).strftime('%m-%d') for t,k,_ in ev if k=='r503'))
print('== アイドル解放 → 同じモデルの次の読み込みまで')
gaps=[]
for i,(t,k,d) in enumerate(ev):
    if k!='idle_unload' or d['model'].startswith('embed'): continue
    nxt=next(((t2,d2) for t2,k2,d2 in ev[i+1:] if k2=='swap' and d2['dst']==d['model']),None)
    gaps.append(((nxt[0]-nxt[1]['sec']-t) if nxt else None, nxt[1]['sec'] if nxt else 0, d['model']))
def bucket(g):
    if g is None: return '再読み込みなし'
    for lim,l in((300,'5 分以内'),(900,'15 分以内'),(1800,'30 分以内'),(3600,'60 分以内')):
        if g<lim: return l
    return '60 分より後'
bc=collections.Counter(bucket(g) for g,_,_ in gaps);print(dict(bc))
for lim in(300,900,1800,3600): print(f'  {lim//60} 分以内に再読み込み: {sum(1 for g,_,_ in gaps if g is not None and g<lim)} 回, 再読み込みの時間 {sum(s for g,s,_ in gaps if g is not None and g<lim)/60:.1f} 分')
print('== 補助（埋め込み・reranker）の停止 → 次の埋め込みの呼び出しまで')
aux=[t for t,k,d in ev if k=='aux_stop']
import bisect
embed_calls.sort();g2=[]
for t in aux:
    i=bisect.bisect_right(embed_calls,t)
    g2.append(embed_calls[i]-t if i<len(embed_calls) else None)
print(len(aux),'回', dict(collections.Counter(bucket(g) for g in g2)))
print('lease が返らず待った:',len([1 for _,k,_ in ev if k=='aux_lease_timeout']),'回 合計',sum(d['sec'] for _,k,d in ev if k=='aux_lease_timeout'),'秒')
print('== 載せ替えの直後の往復（A→B のあと 10 分以内に B→A）')
pp=0
for i,d in enumerate(real):
    pass
rs=[(t,d) for t,k,d in ev if k=='swap' and d['src']!='なし']
for (t1,a),(t2,b) in zip(rs,rs[1:]):
    if a['src']==b['dst'] and a['dst']==b['src'] and t2-t1<600: pp+=1
print('往復',pp,'回 /',len(rs))
print('== 本体の再起動（SIGTERM）',c['restart'],'回')
