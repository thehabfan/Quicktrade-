import io, os, unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import urlencode
import app

NOW=datetime.fromisoformat('2026-12-18T11:30:00-05:00').timestamp()
Q={'bid':100.,'ask':100.1,'stamp':NOW}
class MarketTests(unittest.TestCase):
    def setUp(self):
        self.tm=patch.object(app.time,'time',return_value=NOW);self.tm.start()
    def tearDown(self): self.tm.stop()
    def market(self):
        s=app.initial(market=True)
        with patch.object(app,'fetch_quotes',return_value=({'AAPL':Q.copy()},'Alpaca IEX')):
            app.refresh_quotes(s)
        return s
    def test_quote_validation(self):
        self.assertIsNotNone(app.parse_quote({'bp':100,'ap':101,'t':'2026-12-18T16:30:00.123456789Z'}))
        self.assertIsNone(app.parse_quote({'bp':0,'ap':101,'t':'2026-12-18T16:30:00Z'}))
        self.assertIsNone(app.parse_quote({'bp':100,'ap':99,'t':'2026-12-18T16:30:00Z'}))
    def test_fractional_bid_ask_fill_and_risk(self):
        s=self.market()
        self.assertTrue(app.quote_actionable(s,'AAPL'))
        self.assertTrue(app.trade(s,'AAPL',True))
        p=s['positions']['AAPL'];self.assertGreater(p['qty'],0);self.assertLess(p['qty'],2)
        self.assertAlmostEqual(p['cost'],Q['ask']*app.FX*p['qty']*(1+app.SLIP)+app.FEE)
        self.assertLessEqual(p['cost'],250+1e-8)
        self.assertFalse(app.trade(s,'RY.TO',True))
        self.assertTrue(app.trade(s,'AAPL',False));self.assertLess(s['realized'],0)
    def test_stale_or_offline_blocks_all_orders(self):
        s=self.market();self.assertTrue(app.trade(s,'AAPL',True))
        with patch.object(app,'fetch_quotes',return_value=({},'Feed unavailable')):
            app.refresh_quotes(s)
        self.assertFalse(app.trade(s,'AAPL',False)); self.assertIn('AAPL',s['positions'])
        self.assertFalse(app.quote_actionable(s,'AAPL'))
        s['active_quotes']=['AAPL'];s['quotes']['AAPL']['stamp']=NOW-100
        self.assertFalse(app.trade(s,'AAPL',False))
        self.assertFalse(app.quote_actionable(s,'AAPL',NOW+8*3600))
    def test_no_random_fallback(self):
        s=app.initial(market=True);s['auto']=True
        with patch.object(app,'fetch_quotes',return_value=({},'Feed unavailable')):
            app.tick(s,now=NOW)
        self.assertEqual(s['prices'],{}); self.assertEqual(s['positions'],{})
    def call(self,method='GET',cookie='',data=None,path='/'):
        payload=urlencode(data or {}).encode();result={}
        def start(status,headers): result.update(status=status,headers=dict(headers))
        result['body']=b''.join(app.app({'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_COOKIE':cookie,'CONTENT_LENGTH':str(len(payload)),'wsgi.input':io.BytesIO(payload),'wsgi.url_scheme':'https'},start)).decode()
        return result
    def test_missing_credentials_never_fetch(self):
        with patch.dict(os.environ,{},clear=True),patch.object(app,'fetch_quotes') as fetch:
            r=self.call()
            self.assertIn('Market-data setup required',r['body']);fetch.assert_not_called()
    def test_access_gate(self):
        with patch.dict(os.environ,{'APCA_API_KEY_ID':'test','APCA_API_SECRET_KEY':'secret','QUICKTRADE_ACCESS_CODE':'strong-password-demo'},clear=True):
            with patch.object(app,'fetch_quotes',return_value=({'AAPL':Q.copy()},'Alpaca IEX')) as fetch:
                self.assertIn('Private market paper account',self.call()['body']);fetch.assert_not_called()
                r=self.call('POST',data={'code':'strong-password-demo'}); self.assertEqual(r['status'],'303 See Other')
                auth=r['headers']['Set-Cookie'].split(';')[0];r=self.call(cookie=auth)
                self.assertIn('Fresh IEX',r['body']); self.assertIn('Canadian feed not connected',r['body'])
                self.assertNotIn('strong-password-demo',r['body']);self.assertNotIn('APCA_API_SECRET_KEY',r['body'])
    def test_closed_session(self):
        s=self.market();self.assertFalse(app.quote_actionable(s,'AAPL',NOW+24*3600))
    def test_quote_fetch_endpoint_and_failure(self):
        import json
        from unittest.mock import MagicMock
        with patch.dict(os.environ,{'APCA_API_KEY_ID':'test','APCA_API_SECRET_KEY':'secret','QUICKTRADE_ACCESS_CODE':'strong-password-demo'},clear=True):
            with patch.object(app,'_cache',{'at':0,'quotes':{},'status':''}),patch.object(app,'urlopen') as http:
                http.return_value.__enter__.return_value.read.return_value=json.dumps({'quotes':{'AAPL':{'bp':100,'ap':100.1,'t':'2026-12-18T16:30:00Z'}}}).encode()
                quotes,status=app.fetch_quotes(NOW)
                self.assertEqual(quotes['AAPL']['bid'],100)
                req=http.call_args.args[0];self.assertTrue(req.full_url.startswith('https://data.alpaca.markets/v2/stocks/quotes/latest?'));self.assertIn('feed=iex',req.full_url)
                http.side_effect=TimeoutError()
                result,status=app.fetch_quotes(NOW+20);self.assertEqual(result,{})
    def test_sanitized_diagnostic(self):
        from urllib.error import HTTPError, URLError
        from contextlib import redirect_stdout
        import socket
        credentials={'APCA_API_KEY_ID':'private-demo-id','APCA_API_SECRET_KEY':'private-demo-secret','QUICKTRADE_ACCESS_CODE':'strong-password-demo'}
        with patch.dict(os.environ,credentials,clear=True):
            with patch.object(app,'_cache',{'at':0,'quotes':{},'status':''}),patch.object(app,'urlopen') as http:
                http.side_effect=HTTPError('https://data.alpaca.markets/v2/stocks/quotes/latest',401,'private-demo-secret',{},None)
                stream=io.StringIO()
                with redirect_stdout(stream):
                    q,status=app.fetch_quotes(NOW)
                self.assertEqual(q,{})
                self.assertIn('HTTP 401',status)
                self.assertNotIn('private-demo-secret',status+stream.getvalue())
                self.assertNotIn('private-demo-id',status+stream.getvalue())
                http.side_effect=HTTPError('https://data.alpaca.markets/v2/stocks/quotes/latest',403,'private-demo-id',{},None)
                q,status=app.fetch_quotes(NOW+20);self.assertIn('HTTP 403',status);self.assertEqual(q,{})
                http.side_effect=URLError(socket.gaierror('private-demo-secret'))
                q,status=app.fetch_quotes(NOW+40);self.assertIn('hostname resolution failed',status);self.assertNotIn('private-demo-secret',status)
    def test_placeholder_credentials(self):
        with patch.dict(os.environ,{'APCA_API_KEY_ID':'APCA_API_KEY_ID','APCA_API_SECRET_KEY':'APCA_API_SECRET_KEY','QUICKTRADE_ACCESS_CODE':'strong-password-demo'},clear=True):
            with patch.object(app,'_cache',{'at':0,'quotes':{},'status':''}),patch.object(app,'urlopen') as http:
                q,status=app.fetch_quotes(NOW)
                self.assertEqual(q,{});self.assertIn('copied variable names',status);http.assert_not_called()
    def test_state_cookie_separation(self):
        with patch.dict(os.environ,{},clear=True):
            r=self.call(path='/synthetic');self.assertIn('quicktrade_v2=',r['headers']['Set-Cookie'])
            self.assertIn('Synthetic sandbox',r['body'])
if __name__=='__main__':unittest.main()
