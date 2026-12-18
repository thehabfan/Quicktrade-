"""QuickTrade V2: synthetic paper trading, no broker or market-data connection."""
import base64
import hashlib
import hmac
import html
import json
import math
import os
import random
import secrets
import time
import zlib
from datetime import datetime
from http.cookies import SimpleCookie
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

START = 1000.0
BASE = {'RY.TO': 170., 'TD.TO': 100., 'SHOP.TO': 150., 'AAPL': 230., 'MSFT': 450., 'SPY': 600.}
FX = 1.38
FEE = .25
SLIP = .001
MIN_TRADES = 20
SECRET = os.environ.get('SECRET_KEY', '').encode() or secrets.token_bytes(32)
COOKIE = 'quicktrade_v2'


def today():
    return datetime.now(ZoneInfo('America/Toronto')).date().isoformat()


def initial(day=None):
    return dict(cash=START, prices=BASE.copy(), positions={}, trades=[], auto=False,
                target=1., stop=.75, last=0., allocation=START, reserve=0.,
                realized=0., closed=0, last_scale_closed=0, milestone=START,
                next_milestone=START * 1.10, scales=0, peak=START, lifetime_peak=START,
                reduced=False, drawdown_pause=False, day=day or today(), day_start=START,
                daily_pause=False, message='Ready for synthetic paper trading.',
                csrf=secrets.token_urlsafe(18))


def price(s, ticker):
    return s['prices'][ticker] * (1 if ticker.endswith('.TO') else FX)


def proceeds(s, ticker, quantity):
    return max(0., price(s, ticker) * quantity * (1-SLIP) - FEE)


def equity(s):
    return s['cash'] + sum(proceeds(s, t, p['qty']) for t, p in s['positions'].items())


def drawdown(s):
    return max(0., 1-equity(s)/s['peak']) if s['peak'] > 0 else 0.


def daily_loss(s):
    return max(0., 1-equity(s)/s['day_start']) if s['day_start'] > 0 else 0.


def roll_day(s, day=None):
    day = day or today()
    if s['day'] != day:
        s['day'], s['day_start'], s['daily_pause'] = day, equity(s), False


def apply_risk(s):
    e = equity(s)
    s['lifetime_peak'] = max(s['lifetime_peak'], e)
    if e > s['peak'] + .000001:
        s['peak'], s['reduced'] = e, False
    dd = drawdown(s)
    if dd >= .05 - 1e-10 and not s['reduced']:
        s['allocation'] *= .95
        s['reduced'] = True
        s['message'] = '5% drawdown: trading allocation reduced by 5% (once per peak).'
    if dd >= .10 - 1e-10 and not s['drawdown_pause']:
        s['drawdown_pause'] = True
        s['message'] = '10% drawdown: new entries paused. Review before resuming.'
    if daily_loss(s) >= .02 - 1e-10 and not s['daily_pause']:
        s['daily_pause'] = True
        s['message'] = '2% daily loss: new entries paused until the next Toronto calendar day.'


def apply_scale(s):
    # Net realized gains AND marked-to-liquidation equity must clear the milestone.
    # At least 20 newly closed trades are required per increase; no repeated increases
    # from one crossing or from a temporary price spike.
    if s['drawdown_pause'] or s['daily_pause'] or drawdown(s) >= .05:
        return False
    eligible = min(START + s['realized'], equity(s))
    if eligible + 1e-8 < s['next_milestone'] or s['closed'] - s['last_scale_closed'] < MIN_TRADES:
        return False
    old = s['allocation']
    step_gain = s['next_milestone'] - s['milestone']
    s['allocation'] = old * 1.05
    s['reserve'] += max(0., step_gain - (s['allocation'] - old))
    s['milestone'] = s['next_milestone']
    s['next_milestone'] = s['milestone'] + .10 * s['allocation']
    s['last_scale_closed'] = s['closed']
    s['scales'] += 1
    s['message'] = 'Milestone achieved: trading allocation increased by 5%; remaining milestone gains reserved.'
    return True


def budget(s):
    held = sum(p['cost'] for p in s['positions'].values())
    return max(0., min(s['cash'] - s['reserve'], s['allocation'] - held,
                       equity(s) - s['reserve'] - held, .25 * s['allocation']))


def size(s, ticker):
    """Whole-share entry; estimate loss at adverse price move including friction."""
    p = price(s, ticker)
    cap = budget(s)
    qty = max(0, math.floor((cap-FEE)/(p*(1+SLIP))))
    risk_limit = .005 * min(s['allocation'], equity(s))
    while qty > 0:
        cost = p * qty * (1+SLIP) + FEE
        stop_exit = max(0., p * qty * (1-s['stop']/100) * (1-SLIP) - FEE)
        if cost-stop_exit <= risk_limit + 1e-8:
            return qty
        qty -= 1
    return 0


def trade(s, ticker, buy):
    if ticker not in s['prices']:
        return False
    if buy:
        apply_risk(s)
        if s['drawdown_pause'] or s['daily_pause']:
            s['message'] = 'New entries blocked by risk controls. Selling remains available.'
            return False
        if ticker in s['positions'] or len(s['positions']) >= 3:
            s['message'] = 'Entry blocked: already held or three-position limit reached.'
            return False
        qty = size(s, ticker)
        if not qty:
            s['message'] = 'Entry blocked: one whole share exceeds the cash, allocation or estimated risk limit.'
            return False
        cost = price(s,ticker)*qty*(1+SLIP)+FEE
        s['cash'] -= cost
        s['positions'][ticker] = {'qty':qty,'cost':cost,'target':s['target'],'stop':s['stop']}
        s['trades'].insert(0,[ticker,'BUY',qty,round(cost,2),None])
        s['message'] = f'Bought {qty} simulated share(s) of {ticker}.'
    else:
        if ticker not in s['positions']:
            s['message'] = 'No position to sell.'
            return False
        pos = s['positions'].pop(ticker)
        amount = proceeds(s,ticker,pos['qty'])
        pnl = amount-pos['cost']
        s['cash'] += amount
        s['realized'] += pnl
        s['closed'] += 1
        s['trades'].insert(0,[ticker,'SELL',pos['qty'],round(amount,2),round(pnl,2)])
        s['message'] = f'Sold {pos["qty"]} simulated share(s) of {ticker}.'
    s['trades'] = s['trades'][:15]
    apply_risk(s)
    apply_scale(s)
    return True


def tick(s, now=None, rng=None):
    now = time.time() if now is None else now
    if now-s['last'] < 2:
        return
    rng = rng or random
    roll_day(s)
    old = s['prices'].copy()
    for t in old:
        s['prices'][t] = round(max(.01, old[t]*(1+rng.gauss(0,.003))),2)
    apply_risk(s)
    # Manage open positions even when new entries are paused. Every price tick is simulated.
    for t, pos in list(s['positions'].items()):
        net_return = (proceeds(s,t,pos['qty'])-pos['cost'])/pos['cost']*100
        if net_return >= pos['target'] or net_return <= -pos['stop']:
            trade(s,t,False)
    apply_risk(s)
    apply_scale(s)
    if s['auto'] and not s['drawdown_pause'] and not s['daily_pause']:
        for t in old:
            if len(s['positions']) >= 3 or s['drawdown_pause'] or s['daily_pause']:
                break
            if t not in s['positions'] and s['prices'][t] > old[t]*1.002:
                trade(s,t,True)
    s['last'] = now


def review(s):
    if not s['drawdown_pause'] or s['positions']:
        s['message'] = 'Review requires a drawdown pause and all positions closed.'
        return False
    if s['daily_pause']:
        s['message'] = 'Daily loss pause is still active; review again on the next Toronto calendar day.'
        return False
    s['peak'] = equity(s)
    s['reduced'] = False
    s['drawdown_pause'] = False
    s['auto'] = False
    s['message'] = 'Risk reference reset at current equity; historical peak and milestone retained. Automatic mode is OFF.'
    return True


def encode(s):
    data = base64.urlsafe_b64encode(zlib.compress(json.dumps(s,separators=(',',':')).encode())).decode()
    return data + '.' + hmac.new(SECRET,data.encode(),hashlib.sha256).hexdigest()


def decode(value):
    try:
        data, signature = value.rsplit('.',1)
        if not hmac.compare_digest(signature,hmac.new(SECRET,data.encode(),hashlib.sha256).hexdigest()):
            return None
        return json.loads(zlib.decompress(base64.urlsafe_b64decode(data)))
    except (ValueError, TypeError, zlib.error, UnicodeError):
        return None


def esc(v): return html.escape(str(v), quote=True)
def dollars(v): return f'${v:,.2f}'
def signed(v): return f'{v:+,.2f}'


def page(s):
    e=equity(s)
    held=sum(p['cost'] for p in s['positions'].values())
    status='DRAWDOWN PAUSE' if s['drawdown_pause'] else 'DAILY LOSS PAUSE' if s['daily_pause'] else 'AUTO ON' if s['auto'] else 'MANUAL'
    blocked=s['drawdown_pause'] or s['daily_pause']
    csrf=f'<input type="hidden" name="csrf" value="{esc(s["csrf"])}">'
    def form(action, label, extra='', attrs=''):
        return f'<form method="post" {attrs}>{csrf}<button name="action" value="{action}">{label}</button>{extra}</form>'
    watch=''
    for t,p in s['prices'].items():
        pos=s['positions'].get(t)
        q=pos['qty'] if pos else 0
        net=proceeds(s,t,q)-pos['cost'] if pos else 0
        buy_disabled=' disabled' if blocked or q or len(s['positions'])>=3 or not size(s,t) else ''
        sell_disabled='' if q else ' disabled'
        watch+=f'<tr><td><strong>{esc(t)}</strong><br><small>{"CAD" if t.endswith(".TO") else "USD"}</small></td><td>{p:,.2f}</td><td>{dollars(price(s,t))}</td><td>{q}</td><td class="{ "positive" if net>=0 else "negative"}">{signed(net) if q else "—"}</td><td><form method="post">{csrf}<input type="hidden" name="ticker" value="{esc(t)}"><button name="action" value="buy"{buy_disabled}>Buy</button> <button class="secondary" name="action" value="sell"{sell_disabled}>Sell</button></form></td></tr>'
    trades=''.join(f'<tr><td>{esc(t[0])}</td><td>{esc(t[1])}</td><td>{t[2]}</td><td>{dollars(t[3])}</td><td>{signed(t[4]) if t[4] is not None else "—"}</td></tr>' for t in s['trades']) or '<tr><td colspan="5">No trades yet.</td></tr>'
    progress=min(100,max(0,(min(START+s['realized'],e)-s['milestone'])/max(.01,s['next_milestone']-s['milestone'])*100))
    auto_js='<script>setTimeout(()=>document.querySelector("#tick button").click(),5000)</script>' if s['auto'] else ''
    review_button=form('review','Acknowledge review &amp; reset risk reference',attrs='onsubmit="return confirm(\'Reset the risk reference at current equity? Historical peak stays recorded.\')"') if s['drawdown_pause'] and not s['positions'] and not s['daily_pause'] else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>QuickTrade V2</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#0b1220;color:#e7eef9;font:15px system-ui,sans-serif}}main{{max-width:1100px;margin:auto;padding:24px}}header{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}}h1{{font-size:29px;letter-spacing:-1px;margin:0}}h2{{font-size:18px;margin:0 0 14px}}p{{line-height:1.5}}small,.muted{{color:#a4b5ce}}section{{background:#142136;border:1px solid #293b55;border-radius:14px;padding:18px;margin:16px 0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px}}.metric{{background:#101b2d;border-radius:9px;padding:13px}}.metric strong{{display:block;font-size:22px;margin-top:5px;font-variant-numeric:tabular-nums}}.positive{{color:#6ee7b7}}.negative{{color:#fca5a5}}.status{{background:#203b46;padding:8px 12px;border-radius:30px;font-weight:700}}.halt{{background:#55333b;color:#ffc2c2}}.notice{{padding:10px 13px;border-left:3px solid #56c6aa;background:#102c35;margin:14px 0}}.bar{{height:8px;background:#23354b;border-radius:10px;overflow:hidden}}.bar span{{display:block;background:#56c6aa;height:100%}}.controls{{display:flex;gap:12px;align-items:end;flex-wrap:wrap}}label{{display:block;color:#c1d0e4;font-size:13px}}input,button{{font:inherit;border-radius:7px;border:1px solid #456080;padding:9px 12px}}input{{background:#0b1627;color:#fff;width:92px}}button{{background:#67d8b7;color:#0b2530;font-weight:700;cursor:pointer}}button.secondary{{background:#263a56;color:#d7e6fa}}button:disabled{{opacity:.35;cursor:not-allowed}}form{{display:inline-block;margin:2px 0}}.table-scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{padding:12px 8px;border-bottom:1px solid #293b55;text-align:left}}th{{color:#a4b5ce;font-size:12px;text-transform:uppercase}}footer{{font-size:12px;color:#a4b5ce}}@media(max-width:600px){{main{{padding:12px}}section{{padding:12px}}.metric strong{{font-size:19px}}}}
    </style></head><body><main><header><div><h1>QuickTrade V2</h1><small>Synthetic paper trading · CAD · No real orders</small></div><span class="status {'halt' if blocked else ''}">{status}</span></header>
    <section><div class="grid"><div class="metric"><small>Account equity</small><strong>{dollars(e)}</strong></div><div class="metric"><small>Net P/L</small><strong class="{'positive' if e>=START else 'negative'}">{signed(e-START)}</strong></div><div class="metric"><small>Trading allocation</small><strong>{dollars(s['allocation'])}</strong></div><div class="metric"><small>Reserve target</small><strong>{dollars(s['reserve'])}</strong></div><div class="metric"><small>Cash</small><strong>{dollars(s['cash'])}</strong></div></div><p class="muted">Entry budget now: {dollars(budget(s))} · invested cost: {dollars(held)} · realized net P/L: {signed(s['realized'])} CAD</p></section>
    <section><h2>10% / 5% capital scaling</h2><div class="grid"><div class="metric"><small>Next equity milestone</small><strong>{dollars(s['next_milestone'])}</strong></div><div class="metric"><small>Closed trades since increase</small><strong>{min(MIN_TRADES,s['closed']-s['last_scale_closed'])} / {MIN_TRADES}</strong></div><div class="metric"><small>Allocation increases</small><strong>{s['scales']}</strong></div></div><p>Milestone progress (realized gains and equity must both qualify): {progress:.1f}%</p><div class="bar"><span style="width:{progress:.2f}%"></span></div><p class="muted">Each milestone adds 5% to the allocation, reserves the remaining milestone gains, and requires 20 newly closed trades. No additional deposits.</p></section>
    <section><h2>Risk controls</h2><div class="grid"><div class="metric"><small>Drawdown from risk peak</small><strong>{drawdown(s)*100:.2f}%</strong><small>5% reduce · 10% pause</small></div><div class="metric"><small>Today's equity loss</small><strong>{daily_loss(s)*100:.2f}%</strong><small>2% entry pause</small></div><div class="metric"><small>Estimated risk / entry limit</small><strong>{dollars(.005*min(s['allocation'],e))}</strong><small>0.5%, including modeled costs</small></div><div class="metric"><small>Historical equity peak</small><strong>{dollars(s['lifetime_peak'])}</strong></div></div><div class="notice" role="status">{esc(s['message'])}</div>{review_button}<p class="muted">Pauses block new buys, not exits. Daily pause resets next Toronto calendar day; drawdown pause requires review with all positions closed. Stop triggers and modeled sizing do not guarantee realized losses stay within limits.</p></section>
    <section><h2>Simulation controls</h2><form method="post" class="controls">{csrf}<div><label for="target">Profit target (%)</label><input id="target" name="target" type="number" min="0.1" max="10" step="0.05" value="{s['target']}"></div><div><label for="stop">Stop trigger (%)</label><input id="stop" name="stop" type="number" min="0.1" max="10" step="0.05" value="{s['stop']}"></div><button name="action" value="settings" class="secondary">Save settings</button><button name="action" value="toggle">{'Stop' if s['auto'] else 'Start'} automatic mode</button></form> {form('tick','Advance simulation',attrs='id="tick"')}<p class="muted">Automatic mode ticks every five seconds while this page is open. Settings apply to new positions. Each entry is capped at 25% of allocation, maximum three open positions, whole shares only.</p></section>
    <section><h2>Watchlist</h2><div class="table-scroll"><table><thead><tr><th>Symbol</th><th>Local price</th><th>CAD price</th><th>Shares</th><th>Open net P/L</th><th>Trade</th></tr></thead><tbody>{watch}</tbody></table></div></section>
    <section><h2>Recent trades</h2><div class="table-scroll"><table><thead><tr><th>Symbol</th><th>Side</th><th>Shares</th><th>CAD amount</th><th>Net P/L (CAD)</th></tr></thead><tbody>{trades}</tbody></table></div></section>
    <footer>Random synthetic price movements do not validate a market strategy. Fixed FX: {FX} CAD/USD; {dollars(FEE)} fee and {SLIP*100:.1f}% slippage per order. Session data stays in a signed browser cookie; it may reset on server restart or cookie deletion. No database, live prices or brokerage access.<p>{form('reset','Reset paper account',attrs='onsubmit="return confirm(\'Reset all simulated trades and balances?\')"')}</p></footer></main>{auto_js}</body></html>'''


def parse_settings(s, data):
    try:
        target=float(data.get('target',[s['target']])[0]); stop=float(data.get('stop',[s['stop']])[0])
        if not(math.isfinite(target) and math.isfinite(stop) and .1<=target<=10 and .1<=stop<=10):
            raise ValueError
        s['target'],s['stop']=target,stop
        return True
    except (ValueError,TypeError):
        s['message']='Invalid settings: target and stop must be between 0.1 and 10%.'
        return False


def app(environ,start_response):
    # Standard WSGI callable, compatible with the existing gunicorn app:app command.
    if environ.get('PATH_INFO','/') not in ('/','/healthz'):
        start_response('404 Not Found',[('Content-Type','text/plain')]); return [b'Not found']
    if environ.get('PATH_INFO')=='/healthz':
        start_response('200 OK',[('Content-Type','text/plain')]); return [b'ok']
    cookies=SimpleCookie()
    try: cookies.load(environ.get('HTTP_COOKIE',''))
    except Exception: pass
    s=decode(cookies[COOKIE].value) if COOKIE in cookies else None
    s=s or initial()
    roll_day(s)
    method=environ.get('REQUEST_METHOD','GET')
    status='200 OK'
    if method=='POST':
        try:
            n=int(environ.get('CONTENT_LENGTH') or 0)
            if n<0 or n>4096: raise ValueError
            data=parse_qs(environ['wsgi.input'].read(n).decode(),keep_blank_values=True)
        except (ValueError, UnicodeError):
            data={}
        if not hmac.compare_digest(data.get('csrf',[''])[0],s['csrf']):
            start_response('403 Forbidden',[('Content-Type','text/plain')]); return [b'Invalid or expired form. Reload the page.']
        action=data.get('action',[''])[0]; t=data.get('ticker',[''])[0]
        if action=='reset': s=initial()
        elif action=='settings':
            if parse_settings(s,data): s['message']='Settings saved for new positions.'
        elif action=='toggle':
            if s['auto']: s['auto']=False; s['message']='Automatic mode stopped.'
            elif parse_settings(s,data):
                s['auto']=True; s['message']='Automatic simulation running; risk pauses still block new entries.'
        elif action in ('buy','sell'): trade(s,t,action=='buy')
        elif action=='tick': tick(s)
        elif action=='review': review(s)
        status='303 See Other'
    elif method!='GET':
        start_response('405 Method Not Allowed',[('Allow','GET, POST')]); return [b'Not allowed']
    secure='; Secure' if environ.get('HTTP_X_FORWARDED_PROTO','').split(',')[0].strip()=='https' or environ.get('wsgi.url_scheme')=='https' else ''
    headers=[('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),('Set-Cookie',f'{COOKIE}={encode(s)}; Path=/; HttpOnly; SameSite=Lax{secure}')]
    if method=='POST':
        headers.append(('Location','/')); start_response(status,headers); return [b'']
    headers.append(('Content-Type','text/html; charset=utf-8'))
    start_response(status,headers); return [page(s).encode()]


if __name__=='__main__':
    from wsgiref.simple_server import make_server
    make_server('0.0.0.0',int(os.environ.get('PORT',10000)),app).serve_forever()
