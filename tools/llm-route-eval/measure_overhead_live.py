"""載っているモデルへ、ゲートウェイ経由と実ポート直結で 1 トークンの要求を交互に送り、往復時間の差を測る。
軽い測定（既定 12 組・max_tokens=1・背景の印）。モデルが載っていなければ何もしない（起動させない）。
使い方: python3 measure_overhead_live.py [組数]"""
import json,sys,time,statistics as st,urllib.request
GW='http://127.0.0.1:8765/api/v1/llm/v1'
H={'x-requested-with':'ControlDeck','x-llm-priority':'background','x-control-deck-client':'api','content-type':'application/json'}
def get(u):
    return json.loads(urllib.request.urlopen(urllib.request.Request(u,headers=H),timeout=10).read())
status=get(GW+'/status')
if not status.get('loaded') or status.get('active_requests') or status.get('background_requests'):
    print('載っているモデルが無いか使用中なので測りません:',status);sys.exit(0)
alias=status['loaded'][0]
models=get(GW+'/models')['data']
# 実ポートは Models の一覧からは出ないので引数か既知の対応で渡す
port=int(sys.argv[2]) if len(sys.argv)>2 else {'qwen3.8-27b-radiance':8100,'swift-heretic-sly':8102,'qwen-flash-next':8096,'maya-deepseek-xs':8101}[alias]
body=lambda m: json.dumps({'model':m,'messages':[{'role':'user','content':'1'}],'max_tokens':1,'temperature':0,'stream':False}).encode()
def post(u,m):
    t=time.perf_counter()
    r=urllib.request.urlopen(urllib.request.Request(u+'/chat/completions',data=body(m),headers=H),timeout=120);r.read()
    return time.perf_counter()-t
n=int(sys.argv[1]) if len(sys.argv)>1 else 12
post(f'http://127.0.0.1:{port}/v1',alias);post(GW,alias)   # 温め（数えない）
g=[];d=[]
for i in range(n):
    if i%2: g.append(post(GW,alias)); d.append(post(f'http://127.0.0.1:{port}/v1',alias))
    else: d.append(post(f'http://127.0.0.1:{port}/v1',alias)); g.append(post(GW,alias))
ms=lambda x:round(x*1000,1)
print(json.dumps({'model':alias,'pairs':n,'gateway_ms':{'median':ms(st.median(g)),'min':ms(min(g)),'max':ms(max(g))},
 'direct_ms':{'median':ms(st.median(d)),'min':ms(min(d)),'max':ms(max(d))},
 'overhead_ms_median':ms(st.median(g)-st.median(d)),'overhead_ms_min':ms(min(g)-min(d))},ensure_ascii=False))
