"""QuickTrade V3: actual IEX quote-powered US paper trading, separate synthetic sandbox. Never submits orders."""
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
import threading
from datetime import timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import socket
import ssl
from urllib.parse import urlencode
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
MARKET_COOKIE = 'quicktrade_v3_market'
AUTH_COOKIE = 'quicktrade_v3_access'
US = ('AAPL', 'MSFT', 'SPY')
CA = ('RY.TO', 'TD.TO', 'SHOP.TO')
MAX_QUOTE_AGE = 90
QUOTE_CACHE_SEC = 15
MARKET_TICK_SEC = 20
_lock = threading.Lock()
_cache = {'at': 0., 'quotes': {}, 'status': 'Not connected'}

def data_configured():
    return bool(os.environ.get('APCA_API_KEY_ID') and os.environ.get('APCA_API_SECRET_KEY') and len(os.environ.get('QUICKTRADE_ACCESS_CODE',''))>=12)

def access_code():
    return os.environ.get('QUICKTRADE_ACCESS_CODE','')

def access_token():
    return hmac.new(SECRET, ('quicktrade-access:'+access_code()).encode(),hashlib.sha256).hexdigest()

def session_window(timestamp=None):
    d=datetime.fromtimestamp(time.time() if timestamp is None else timestamp,ZoneInfo('America/Toronto'))
    return d.weekday()<5 and 9*60+30 <= d.hour*60+d.minute < 16*60

def parse_quote(q):
    try:
        bid=float(q['bp']); ask=float(q['ap'])
        parsed=datetime.fromisoformat(str(q['t']).replace('Z','+00:00'))
        if parsed.tzinfo is None: return None
        stamp=parsed.timestamp()
        if not all(math.isfinite(v) for v in (bid,ask,stamp)) or bid<=0 or ask<bid: return None
        return {'bid':bid,'ask':ask,'stamp':stamp}
    except (ValueError, TypeError, KeyError, OverflowError):
        return None

def quote_http_diagnostic(code):
    # Fixed, sanitized categories; never quote an upstream HTTP body or exception.
    return {
        400: 'Alpaca rejected the quote request (HTTP 400). Trading blocked.',
        401: 'Alpaca rejected the API credentials (HTTP 401). Check the paper API key and secret. Trading blocked.',
        403: 'Alpaca denied IEX quote access (HTTP 403). Check paper credentials and market-data entitlement. Trading blocked.',
        404: 'Alpaca quote endpoint not found (HTTP 404). Trading blocked.',
        429: 'Alpaca data rate limit reached (HTTP 429). Retry later. Trading blocked.',
    }.get(code, f'Alpaca service error (HTTP {code}). Trading blocked.' if 500<=code<600 else f'Alpaca request failed (HTTP {code}). Trading blocked.')

def fetch_quotes(now=None):
    # Market-data GET only; no brokerage connection or order API.
    now=time.time() if now is None else now
    if not data_configured(): return {}, 'Alpaca keys and private access code required'
    with _lock:
        if now-_cache['at']<QUOTE_CACHE_SEC: return _cache['quotes'].copy(),_cache['status']
        quotes={};status='Feed unavailable; trading blocked'
        key=os.environ['APCA_API_KEY_ID'].strip()
        secret=os.environ['APCA_API_SECRET_KEY'].strip()
        # Detect copied environment-variable labels without showing any values.
        placeholders={'APCA_API_KEY_ID','APCA_API_SECRET_KEY','YOUR_API_KEY_ID','YOUR_API_SECRET_KEY','YOUR_ALPACA_KEY_ID','YOUR_ALPACA_SECRET_KEY'}
        if not key or not secret or key.upper() in placeholders or secret.upper() in placeholders:
            status='Alpaca credentials are blank or look like copied variable names. Enter the actual paper API key and secret. Trading blocked.'
        else:
            try:
                url='https://data.alpaca.markets/v2/stocks/quotes/latest?'+urlencode({'symbols':','.join(US),'feed':'iex','currency':'USD'})
                req=Request(url,headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret,'Accept':'application/json','User-Agent':'QuickTrade-Paper/3'})
                with urlopen(req,timeout=5) as res:
                    raw=json.loads(res.read(200000))
                if not isinstance(raw,dict) or not isinstance(raw.get('quotes'),dict):
                    status='Alpaca returned an unexpected quote response. Trading blocked.'
                else:
                    for ticker in US:
                        q=parse_quote(raw['quotes'].get(ticker,{}))
                        if q: quotes[ticker]=q
                    status='Alpaca IEX • US only' if quotes else 'Alpaca responded, but no valid bid/ask quotes were returned. Trading blocked.'
            except HTTPError as err:
                status=quote_http_diagnostic(err.code)
            except (TimeoutError,socket.timeout):
                status='Alpaca quote request timed out. Trading blocked.'
            except URLError as err:
                reason=err.reason
                if isinstance(reason,ssl.SSLError):
                    status='Secure connection to Alpaca failed. Trading blocked.'
                elif isinstance(reason,socket.gaierror):
                    status='Alpaca hostname resolution failed. Trading blocked.'
                elif isinstance(reason,(TimeoutError,socket.timeout)):
                    status='Alpaca quote request timed out. Trading blocked.'
                else:
                    status='Network connection to Alpaca failed. Trading blocked.'
            except (json.JSONDecodeError,UnicodeError):
                status='Alpaca returned an unreadable data response. Trading blocked.'
            except Exception:
                status='Unexpected market-data error. Trading blocked.'
        if status!=_cache['status']:
            print('QuickTrade market data: '+status,flush=True)
        _cache.update(at=now,quotes=quotes,status=status)
        return quotes.copy(),status

def quote_actionable(s,ticker,now=None):
    if not s.get('market'): return ticker in s['prices']
    now=time.time() if now is None else now
    q=s.get('quotes',{}).get(ticker)
    return bool(ticker in s.get('active_quotes',[]) and q and session_window(now) and session_window(q['stamp']) and -5<=now-q['stamp']<=MAX_QUOTE_AGE and (q['ask']-q['bid'])/q['ask']<=.003)

def refresh_quotes(s,now=None):
    quotes,status=fetch_quotes(now)
    s['active_quotes']=list(quotes)
    s['feed_status']=status
    for t,q in quotes.items():
        # Keep last-known price for valuation if feed later fails. Never order at it.
        s['quotes'][t]=q
        s['prices'][t]=(q['bid']+q['ask'])/2
    return quotes

def held_fresh(s,now=None):
    return all(quote_actionable(s,t,now) for t in s['positions'])



def today():
    return datetime.now(ZoneInfo('America/Toronto')).date().isoformat()


def initial(day=None, market=False):
    return dict(market=market, quotes={}, active_quotes=[], feed_status='Waiting for a real quote', cash=START, prices={} if market else BASE.copy(), positions={}, trades=[], auto=False,
                target=1., stop=.75, last=0., allocation=START, reserve=0.,
                realized=0., closed=0, last_scale_closed=0, milestone=START,
                next_milestone=START * 1.10, scales=0, peak=START, lifetime_peak=START,
                reduced=False, drawdown_pause=False, day=day or today(), day_start=START,
                daily_pause=False, message='Ready for market-data paper trading.' if market else 'Ready for synthetic paper trading.',
                csrf=secrets.token_urlsafe(18))


def price(s, ticker):
    return s['prices'][ticker] * (1 if ticker.endswith('.TO') else FX)


def entry_price(s,ticker):
    return (s['quotes'][ticker]['ask']*FX if s.get('market') else price(s,ticker))

def exit_price(s,ticker):
    return (s['quotes'][ticker]['bid']*FX if s.get('market') else price(s,ticker))

def proceeds(s, ticker, quantity):
    return max(0., exit_price(s,ticker) * quantity * (1-SLIP) - FEE)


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
    if s.get('market'):
        if not quote_actionable(s,ticker) or not held_fresh(s): return 0
        p=entry_price(s,ticker); b=exit_price(s,ticker)
        cap=budget(s); risk_limit=.005*min(s['allocation'],equity(s))
        unit_loss=p*(1+SLIP)-b*(1-s['stop']/100)*(1-SLIP)
        n=min(max(0.,cap-FEE)/(p*(1+SLIP)),max(0.,risk_limit-2*FEE)/max(.00001,unit_loss))
        return max(0,math.floor(n*1000+1e-9)/1000)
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
    if ticker not in s['prices'] or not quote_actionable(s,ticker):
        s['message']='Trading blocked: no current actionable quote during the regular market session.'
        return False
    if buy:
        apply_risk(s)
        if s.get('market') and not held_fresh(s):
            s['message']='New entries blocked while any held quote is unavailable or stale.'
            return False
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
        cost = entry_price(s,ticker)*qty*(1+SLIP)+FEE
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
    previous_stamps={t:q['stamp'] for t,q in s.get('quotes',{}).items()}
    if s.get('market'):
        refresh_quotes(s,now)
        if not any(quote_actionable(s,t,now) for t in s['active_quotes']):
            s['message']='Waiting for a fresh regular-session market quote. No trades placed.'
            s['last']=now
            return
    else:
        for t in old:
            s['prices'][t] = round(max(.01, old[t]*(1+rng.gauss(0,.003))),2)
    apply_risk(s)
    # Manage open positions even when new entries are paused. Every price tick is simulated.
    for t, pos in list(s['positions'].items()):
        if not quote_actionable(s,t,now): continue
        net_return = (proceeds(s,t,pos['qty'])-pos['cost'])/pos['cost']*100
        if net_return >= pos['target'] or net_return <= -pos['stop']:
            trade(s,t,False)
    apply_risk(s)
    apply_scale(s)
    if s['auto'] and not s['drawdown_pause'] and not s['daily_pause']:
        for t in old:
            if len(s['positions']) >= 3 or s['drawdown_pause'] or s['daily_pause']:
                break
            if s.get('market') and (not quote_actionable(s,t,now) or s['quotes'][t]['stamp']<=previous_stamps.get(t,0) or not held_fresh(s,now)): continue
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
    market=s.get('market',False)
    e=equity(s)
    held=sum(p['cost'] for p in s['positions'].values())
    status='DRAWDOWN PAUSE' if s['drawdown_pause'] else 'DAILY LOSS PAUSE' if s['daily_pause'] else 'AUTO ON' if s['auto'] else 'MANUAL'
    blocked=s['drawdown_pause'] or s['daily_pause']
    csrf=f'<input type="hidden" name="csrf" value="{esc(s["csrf"])}">'
    def form(action, label, extra='', attrs=''):
        return f'<form method="post" {attrs}>{csrf}<button name="action" value="{action}">{label}</button>{extra}</form>'
    watch=''
    for t in (BASE if market else s['prices']):
        p=s['prices'].get(t)
        pos=s['positions'].get(t)
        q=pos['qty'] if pos else 0
        net=proceeds(s,t,q)-pos['cost'] if pos else 0
        buy_disabled=' disabled' if blocked or q or len(s['positions'])>=3 or not quote_actionable(s,t) or not size(s,t) else ''
        sell_disabled='' if q and quote_actionable(s,t) else ' disabled'
        price_label=f'{p:,.2f}' if p is not None else '—'
        cad_label=dollars(price(s,t)) if p is not None else '—'
        if market:
            quote=s.get('quotes',{}).get(t)
            if t in CA: quote_label='Canadian feed not connected'
            elif quote_actionable(s,t):
                quote_label=f'Fresh IEX · bid {quote["bid"]:.2f} / ask {quote["ask"]:.2f}'
            elif quote:
                quote_label='Last known · not tradeable'
            else: quote_label='Waiting for quote'
            if quote:
                quote_label+=' · '+datetime.fromtimestamp(quote['stamp'],ZoneInfo('America/Toronto')).strftime('%b %d %H:%M:%S ET')
        else: quote_label='Synthetic'
        watch+=f'<tr><td><strong>{esc(t)}</strong><br><small>{"CAD" if t.endswith(".TO") else "USD"}</small></td><td>{price_label}<br><small>{esc(quote_label)}</small></td><td>{cad_label}</td><td>{q:g}</td><td class="{ "positive" if net>=0 else "negative"}">{signed(net) if q else "—"}</td><td><form method="post">{csrf}<input type="hidden" name="ticker" value="{esc(t)}"><button name="action" value="buy"{buy_disabled}>Buy</button> <button class="secondary" name="action" value="sell"{sell_disabled}>Sell</button></form></td></tr>'
    trades=''.join(f'<tr><td>{esc(t[0])}</td><td>{esc(t[1])}</td><td>{t[2]}</td><td>{dollars(t[3])}</td><td>{signed(t[4]) if t[4] is not None else "—"}</td></tr>' for t in s['trades']) or '<tr><td colspan="5">No trades yet.</td></tr>'
    progress=min(100,max(0,(min(START+s['realized'],e)-s['milestone'])/max(.01,s['next_milestone']-s['milestone'])*100))
    auto_js=f'<script>setTimeout(()=>document.querySelector("#tick button").click(),{MARKET_TICK_SEC*1000 if market else 5000})</script>' if s['auto'] else ''
    any_quote=any(quote_actionable(s,t) for t in s['prices'])
    toggle_disabled=' disabled' if market and not s['auto'] and not any_quote else ''
    mode_label='Real US quote data • virtual CAD account • no real orders' if market else 'Synthetic sandbox • virtual CAD account • no real orders'
    nav='<a href="/synthetic">Synthetic sandbox</a>' if market else '<a href="/">Market paper trading</a>'
    mode_notice=('<section><h2>Market data connection</h2><p>'+esc(s['feed_status'])+'</p><p class="muted">Alpaca IEX only (not the consolidated US market). TSX symbols are visible but disabled until a Canadian feed is authorized. Quotes older than 90 seconds, outside regular hours, missing or with a bid/ask spread wider than 0.3% are not actionable. Account uses last known quotes for valuation when a feed is unavailable. Fractional paper shares, bid/ask, modeled fees, slippage, and fixed FX are used. No order API is connected.</p></section>') if market else ''
    footer=('Alpaca IEX quote feed is limited to one exchange. Paper fills are model estimates, not actual executions. Fixed FX: ' if market else 'Random synthetic price movements do not validate a market strategy. Fixed FX: ')
    timing='20 seconds while this page is open; fractional shares to 0.001' if market else 'five seconds while this page is open; whole shares only'
    review_button=form('review','Acknowledge review &amp; reset risk reference',attrs='onsubmit="return confirm(\'Reset the risk reference at current equity? Historical peak stays recorded.\')"') if s['drawdown_pause'] and not s['positions'] and not s['daily_pause'] else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>QuickTrade V3</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#0b1220;color:#e7eef9;font:15px system-ui,sans-serif}}main{{max-width:1100px;margin:auto;padding:24px}}header{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}}h1{{font-size:29px;letter-spacing:-1px;margin:0}}h2{{font-size:18px;margin:0 0 14px}}p{{line-height:1.5}}small,.muted{{color:#a4b5ce}}section{{background:#142136;border:1px solid #293b55;border-radius:14px;padding:18px;margin:16px 0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px}}.metric{{background:#101b2d;border-radius:9px;padding:13px}}.metric strong{{display:block;font-size:22px;margin-top:5px;font-variant-numeric:tabular-nums}}.positive{{color:#6ee7b7}}.negative{{color:#fca5a5}}.status{{background:#203b46;padding:8px 12px;border-radius:30px;font-weight:700}}.halt{{background:#55333b;color:#ffc2c2}}.notice{{padding:10px 13px;border-left:3px solid #56c6aa;background:#102c35;margin:14px 0}}.bar{{height:8px;background:#23354b;border-radius:10px;overflow:hidden}}.bar span{{display:block;background:#56c6aa;height:100%}}.controls{{display:flex;gap:12px;align-items:end;flex-wrap:wrap}}label{{display:block;color:#c1d0e4;font-size:13px}}input,button{{font:inherit;border-radius:7px;border:1px solid #456080;padding:9px 12px}}input{{background:#0b1627;color:#fff;width:92px}}button{{background:#67d8b7;color:#0b2530;font-weight:700;cursor:pointer}}button.secondary{{background:#263a56;color:#d7e6fa}}button:disabled{{opacity:.35;cursor:not-allowed}}form{{display:inline-block;margin:2px 0}}.table-scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{padding:12px 8px;border-bottom:1px solid #293b55;text-align:left}}th{{color:#a4b5ce;font-size:12px;text-transform:uppercase}}footer{{font-size:12px;color:#a4b5ce}}a{{color:#67d8b7}}@media(max-width:600px){{main{{padding:12px}}section{{padding:12px}}.metric strong{{font-size:19px}}}}
    </style></head><body><main><header><div><h1>QuickTrade V3</h1><small>{mode_label}</small><p>{nav}</p></div><span class="status {'halt' if blocked else ''}">{status}</span></header>
    {mode_notice}<section><div class="grid"><div class="metric"><small>Account equity</small><strong>{dollars(e)}</strong></div><div class="metric"><small>Net P/L</small><strong class="{'positive' if e>=START else 'negative'}">{signed(e-START)}</strong></div><div class="metric"><small>Trading allocation</small><strong>{dollars(s['allocation'])}</strong></div><div class="metric"><small>Reserve target</small><strong>{dollars(s['reserve'])}</strong></div><div class="metric"><small>Cash</small><strong>{dollars(s['cash'])}</strong></div></div><p class="muted">Entry budget now: {dollars(budget(s))} · invested cost: {dollars(held)} · realized net P/L: {signed(s['realized'])} CAD</p></section>
    <section><h2>10% / 5% capital scaling</h2><div class="grid"><div class="metric"><small>Next equity milestone</small><strong>{dollars(s['next_milestone'])}</strong></div><div class="metric"><small>Closed trades since increase</small><strong>{min(MIN_TRADES,s['closed']-s['last_scale_closed'])} / {MIN_TRADES}</strong></div><div class="metric"><small>Allocation increases</small><strong>{s['scales']}</strong></div></div><p>Milestone progress (realized gains and equity must both qualify): {progress:.1f}%</p><div class="bar"><span style="width:{progress:.2f}%"></span></div><p class="muted">Each milestone adds 5% to the allocation, reserves the remaining milestone gains, and requires 20 newly closed trades. No additional deposits.</p></section>
    <section><h2>Risk controls</h2><div class="grid"><div class="metric"><small>Drawdown from risk peak</small><strong>{drawdown(s)*100:.2f}%</strong><small>5% reduce · 10% pause</small></div><div class="metric"><small>Today's equity loss</small><strong>{daily_loss(s)*100:.2f}%</strong><small>2% entry pause</small></div><div class="metric"><small>Estimated risk / entry limit</small><strong>{dollars(.005*min(s['allocation'],e))}</strong><small>0.5%, including modeled costs</small></div><div class="metric"><small>Historical equity peak</small><strong>{dollars(s['lifetime_peak'])}</strong></div></div><div class="notice" role="status">{esc(s['message'])}</div>{review_button}<p class="muted">Pauses block new buys, not exits. Daily pause resets next Toronto calendar day; drawdown pause requires review with all positions closed. Stop triggers and modeled sizing do not guarantee realized losses stay within limits.</p></section>
    <section><h2>Simulation controls</h2><form method="post" class="controls">{csrf}<div><label for="target">Profit target (%)</label><input id="target" name="target" type="number" min="0.1" max="10" step="0.05" value="{s['target']}"></div><div><label for="stop">Stop trigger (%)</label><input id="stop" name="stop" type="number" min="0.1" max="10" step="0.05" value="{s['stop']}"></div><button name="action" value="settings" class="secondary">Save settings</button><button name="action" value="toggle"{toggle_disabled}>{'Stop' if s['auto'] else 'Start'} automatic mode</button></form> {form('tick','Advance simulation',attrs='id="tick"')}<p class="muted">Automatic mode checks every {timing}. Settings apply to new positions. Each entry is capped at 25% of allocation, maximum three open positions.</p></section>
    <section><h2>Watchlist</h2><div class="table-scroll"><table><thead><tr><th>Symbol</th><th>Local price</th><th>CAD price</th><th>Shares</th><th>Open net P/L</th><th>Trade</th></tr></thead><tbody>{watch}</tbody></table></div></section>
    <section><h2>Recent trades</h2><div class="table-scroll"><table><thead><tr><th>Symbol</th><th>Side</th><th>Shares</th><th>CAD amount</th><th>Net P/L (CAD)</th></tr></thead><tbody>{trades}</tbody></table></div></section>
    <footer>{footer}{FX} CAD/USD; {dollars(FEE)} fee and {SLIP*100:.1f}% slippage per order. Session data stays in a signed browser cookie; it may reset on server restart or cookie deletion. No database or brokerage order access.<p>{form('reset','Reset paper account',attrs='onsubmit="return confirm(\'Reset all simulated trades and balances?\')"')}</p></footer></main>{auto_js}</body></html>'''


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


def read_form(environ):
    try:
        n=int(environ.get('CONTENT_LENGTH') or 0)
        if n<0 or n>4096: raise ValueError
        return parse_qs(environ['wsgi.input'].read(n).decode(),keep_blank_values=True)
    except (ValueError,UnicodeError,KeyError):
        return {}

def setup_page(ready,error=''):
    if ready:
        body='<p>Enter your private QuickTrade access code to view your licensed market-data paper trading account.</p><form method="post"><label for="code">Access code</label><input id="code" name="code" type="password" autocomplete="current-password" required><button>Unlock market paper account</button></form>'
    else:
        body='<p>Market-data connection is not configured yet. The market paper account will not generate prices or place simulated trades until credentials and a private access code are configured.</p><ol><li>Create an Alpaca paper/data account and generate paper API credentials.</li><li>In Render Environment, set APCA_API_KEY_ID, APCA_API_SECRET_KEY, and QUICKTRADE_ACCESS_CODE (a private strong passphrase, at least 12 characters).</li><li>Reload and unlock your market paper account. Do not send API secrets in chat.</li></ol><p><a href="https://alpaca.markets/">Alpaca</a> • <a href="https://dashboard.render.com/">Render dashboard</a></p>'
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>QuickTrade V3</title><style>body{{background:#0b1220;color:#e7eef9;font:16px system-ui,sans-serif;max-width:680px;margin:70px auto;padding:20px}}section{{background:#142136;padding:24px;border-radius:14px}}h1{{font-size:32px}}a{{color:#67d8b7}}input,button{{display:block;padding:12px;margin-top:10px;font:inherit;border-radius:8px}}button{{background:#67d8b7;color:#0b2530;font-weight:bold}}p,li{{line-height:1.5}}small{{color:#a4b5ce}}</style><h1>QuickTrade V3</h1><small>Real US market quotes • virtual $1,000 CAD • no real orders</small><section><h2>{'Private market paper account' if ready else 'Market-data setup required'}</h2>{body}<p role="status">{esc(error)}</p></section><p><a href="/synthetic">Open synthetic sandbox</a></p><p><small>US data: Alpaca IEX; Canadian live data not connected. Nothing is ordered at a brokerage.</small></p></html>"""

def app(environ,start_response):
    path=environ.get('PATH_INFO','/')
    if path=='/healthz':
        start_response('200 OK',[('Content-Type','text/plain')]); return [b'ok']
    if path not in ('/','/synthetic'):
        start_response('404 Not Found',[('Content-Type','text/plain')]); return [b'Not found']
    market=path=='/'
    cookies=SimpleCookie()
    try: cookies.load(environ.get('HTTP_COOKIE',''))
    except Exception: pass
    method=environ.get('REQUEST_METHOD','GET')
    secure='; Secure' if environ.get('HTTP_X_FORWARDED_PROTO','').split(',')[0].strip()=='https' or environ.get('wsgi.url_scheme')=='https' else ''
    base_headers=[('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer')]
    if method not in ('GET','POST'):
        start_response('405 Method Not Allowed',[('Allow','GET, POST')]); return [b'Not allowed']
    data=read_form(environ) if method=='POST' else {}
    if market:
        ready=data_configured()
        authed=ready and AUTH_COOKIE in cookies and hmac.compare_digest(cookies[AUTH_COOKIE].value,access_token())
        if not authed:
            if ready and method=='POST' and hmac.compare_digest(data.get('code',[''])[0].encode(),access_code().encode()):
                headers=base_headers+[('Set-Cookie',f'{AUTH_COOKIE}={access_token()}; Path=/; HttpOnly; SameSite=Strict{secure}'),('Location','/')]
                start_response('303 See Other',headers);return [b'']
            error='Access code did not match.' if ready and method=='POST' else ''
            start_response('200 OK',base_headers+[('Content-Type','text/html; charset=utf-8')])
            return [setup_page(ready,error).encode()]
    cookie=MARKET_COOKIE if market else COOKIE
    s=decode(cookies[cookie].value) if cookie in cookies else None
    if not s or bool(s.get('market',False))!=market: s=initial(market=market)
    # V2 accounts keep their existing cookie when the signing key is unchanged.
    s.setdefault('market',market)
    roll_day(s)
    if market and method=='GET': refresh_quotes(s)
    if method=='POST':
        if not hmac.compare_digest(data.get('csrf',[''])[0],s['csrf']):
            start_response('403 Forbidden',[('Content-Type','text/plain')]); return [b'Invalid or expired form. Reload the page.']
        action=data.get('action',[''])[0]; t=data.get('ticker',[''])[0]
        if market and action in ('buy','sell','toggle'): refresh_quotes(s)
        if action=='reset': s=initial(market=market)
        elif action=='settings':
            if parse_settings(s,data): s['message']='Settings saved for new positions.'
        elif action=='toggle':
            if s['auto']: s['auto']=False; s['message']='Automatic mode stopped.'
            elif market and not any(quote_actionable(s,t) for t in s['active_quotes']):
                s['message']='Automatic mode blocked: no fresh regular-session quotes.'
            elif parse_settings(s,data):
                s['auto']=True; s['message']='Automatic paper simulation running; risk pauses still block new entries.'
        elif action in ('buy','sell'): trade(s,t,action=='buy')
        elif action=='tick': tick(s)
        elif action=='review': review(s)
    headers=base_headers+[('Set-Cookie',f'{cookie}={encode(s)}; Path=/; HttpOnly; SameSite=Lax{secure}')]
    if method=='POST':
        headers.append(('Location',path)); start_response('303 See Other',headers); return [b'']
    headers.append(('Content-Type','text/html; charset=utf-8'))
    start_response('200 OK',headers); return [page(s).encode()]


if __name__=='__main__':
    from wsgiref.simple_server import make_server
    make_server('0.0.0.0',int(os.environ.get('PORT',10000)),app).serve_forever()
