from flask import Flask, render_template_string, request, redirect, session
import os, random, time
app=Flask(__name__)
app.secret_key=os.environ.get('SECRET_KEY') or os.urandom(32)
BASE={'RY.TO':170,'TD.TO':100,'SHOP.TO':150,'AAPL':230,'MSFT':450,'SPY':600}
FX=1.38

def initial():
 return dict(cash=1000., prices=BASE.copy(), positions={}, trades=[], auto=False,target=1.,stop=0.75,last=0)
def price(s,t): return s['prices'][t]*(1 if t.endswith('.TO') else FX)
def trade(s,t,buy):
 p=price(s,t); fee=.25; slip=.001
 if buy:
  if t in s['positions']: return
  cost=p*(1+slip)+fee
  if cost>min(s['cash'],250): return
  s['cash']-=cost;s['positions'][t]=cost;s['trades'].insert(0,[t,'BUY',round(cost,2),None])
 elif t in s['positions']:
  proceeds=p*(1-slip)-fee; cost=s['positions'].pop(t);s['cash']+=proceeds;s['trades'].insert(0,[t,'SELL',round(proceeds,2),round(proceeds-cost,2)])
 s['trades']=s['trades'][:15]
@app.route('/',methods=['GET','POST'])
def home():
 s=session.get('state',initial())
 if request.method=='POST':
  a=request.form.get('action');t=request.form.get('ticker')
  if a=='reset': s=initial()
  elif a=='toggle':
   try:
    s['target']=max(.1,min(10,float(request.form.get('target',1))));s['stop']=max(.1,min(10,float(request.form.get('stop',.75))))
   except ValueError: pass
   s['auto']=not s['auto']
  elif a in ('buy','sell') and t in BASE: trade(s,t,a=='buy')
  elif a=='tick' and time.time()-s['last']>=2:
   old=s['prices'].copy()
   for t in BASE: s['prices'][t]=round(max(.01,old[t]*(1+random.gauss(0,.003))),2)
   if s['auto']:
    for t,c in list(s['positions'].items()):
     r=(price(s,t)*.999-.25-c)/c*100
     if r>=s['target'] or r<=-s['stop']: trade(s,t,False)
    for t in BASE:
     if len(s['positions'])>=3: break
     if s['prices'][t]>old[t]*1.002: trade(s,t,True)
   s['last']=time.time()
  session['state']=s;return redirect('/')
 equity=s['cash']+sum(price(s,t)*.999-.25 for t in s['positions'])
 return render_template_string(HTML,s=s,equity=equity,price=price,fx=FX)
HTML='''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>QuickTrade</title><style>body{font:16px system-ui;background:#101827;color:#e6edf5;max-width:1000px;margin:auto;padding:24px}section{background:#1c293b;padding:20px;border-radius:12px;margin:16px 0;overflow:auto}h1{margin-bottom:4px}small{color:#aabbd0}button,input{padding:9px;border-radius:6px;border:1px solid #60738c}button{background:#dbeafe;cursor:pointer}input{width:70px}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:10px;border-bottom:1px solid #405069}.metrics{display:flex;gap:30px;flex-wrap:wrap}.metrics strong{display:block;font-size:28px}form{display:inline}</style></head><body><h1>QuickTrade V1</h1><small>Paper trading laboratory · Synthetic prices · CAD accounting</small><section class="metrics"><div>Cash<strong>${{ '%.2f'|format(s.cash) }}</strong></div><div>Equity<strong>${{ '%.2f'|format(equity) }}</strong></div><div>Net P/L<strong>{{ '%+.2f'|format(equity-1000) }} CAD</strong></div></section><section><h2>Simulation controls</h2><p>Automatic mode: <b>{{ 'ON' if s.auto else 'OFF' }}</b></p><form method="post"><input type="hidden" name="action" value="toggle">Profit target % <input name="target" type="number" step="0.1" min="0.1" max="10" value="{{s.target}}"> Stop loss % <input name="stop" type="number" step="0.1" min="0.1" max="10" value="{{s.stop}}"> <button>{{ 'Stop' if s.auto else 'Start' }} automatic mode</button></form><form method="post" id="tick"><button name="action" value="tick">Advance simulation</button></form><p><small>One share per position; maximum three automatic positions, CAD $250 per entry. Automatic mode advances every five seconds while this page is open. Stop losses are simulated triggers, not guaranteed prices.</small></p></section><section><h2>Watchlist</h2><table><tr><th>Symbol</th><th>Local price</th><th>CAD equivalent</th><th>Position</th><th>Trade</th></tr>{% for t,p in s.prices.items() %}<tr><td>{{t}}</td><td>{{'%.2f'|format(p)}} {{'CAD' if t.endswith('.TO') else 'USD'}}</td><td>{{'%.2f'|format(price(s,t))}}</td><td>{{1 if t in s.positions else 0}}</td><td><form method="post"><input type="hidden" name="ticker" value="{{t}}"><button name="action" value="buy">Buy</button> <button name="action" value="sell">Sell</button></form></td></tr>{% endfor %}</table></section><section><h2>Recent trades</h2><table><tr><th>Symbol</th><th>Side</th><th>CAD amount</th><th>Realized P/L</th></tr>{% for t in s.trades %}<tr>{% for v in t %}<td>{{v if v is not none else '—'}}</td>{% endfor %}</tr>{% endfor %}</table></section><section><small>Illustrative fixed FX: {{fx}} CAD/USD; $0.25 fee and 0.1% slippage per order. Random prices do not predict market performance. State is stored in a browser session and may reset on server restart. No real orders or market feeds.</small><p><form method="post" onsubmit="return confirm('Reset your simulation?')"><button name="action" value="reset">Reset simulation</button></form></p></section>{% if s.auto %}<script>setTimeout(()=>document.querySelector('#tick button').click(),5000)</script>{% endif %}</body></html>'''
if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT',10000)))
