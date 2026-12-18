import io, math, unittest
from urllib.parse import urlencode
import app

class RiskTests(unittest.TestCase):
    def test_scale_requires_realized_equity_and_sample(self):
        s=app.initial(); s['cash']=1100; s['realized']=100; s['closed']=19
        self.assertFalse(app.apply_scale(s)); s['closed']=20
        self.assertTrue(app.apply_scale(s)); self.assertAlmostEqual(s['allocation'],1050); self.assertAlmostEqual(s['reserve'],50); self.assertAlmostEqual(s['next_milestone'],1205)
        self.assertFalse(app.apply_scale(s)); s['cash']=1205; s['realized']=205; s['closed']=40
        self.assertTrue(app.apply_scale(s)); self.assertAlmostEqual(s['allocation'],1102.50); self.assertAlmostEqual(s['reserve'],102.50)
    def test_unrealized_gain_does_not_scale(self):
        s=app.initial(); s['cash']=1200; s['closed']=30; self.assertFalse(app.apply_scale(s))
    def test_drawdown_cut_once_and_pause(self):
        s=app.initial(); s['cash']=950; app.apply_risk(s); self.assertAlmostEqual(s['allocation'],950); app.apply_risk(s); self.assertAlmostEqual(s['allocation'],950)
        s['cash']=900; app.apply_risk(s); self.assertTrue(s['drawdown_pause']); self.assertFalse(app.trade(s,'TD.TO',True)); self.assertFalse(app.review(s))
        app.roll_day(s,'2099-01-01'); self.assertFalse(s['daily_pause']); self.assertTrue(app.review(s)); self.assertEqual(s['peak'],900); self.assertEqual(s['lifetime_peak'],1000); self.assertFalse(s['auto'])
    def test_daily_halt_latched_and_exits_allowed(self):
        s=app.initial(); self.assertTrue(app.trade(s,'TD.TO',True)); s['prices']['TD.TO']=90; s['cash']-=20; app.apply_risk(s); self.assertTrue(s['daily_pause']); self.assertFalse(app.trade(s,'RY.TO',True)); self.assertTrue(app.trade(s,'TD.TO',False)); self.assertTrue(s['daily_pause']); app.roll_day(s,'2099-01-01'); self.assertFalse(s['daily_pause'])
    def test_reserves_and_risk_and_cost(self):
        s=app.initial(); s['cash']=1100.;s['allocation']=1050;s['reserve']=50
        qty=app.size(s,'TD.TO');self.assertGreater(qty,0); p=app.price(s,'TD.TO'); cost=p*qty*(1+app.SLIP)+app.FEE; stop_exit=p*qty*(1-s['stop']/100)*(1-app.SLIP)-app.FEE
        self.assertLessEqual(cost-stop_exit,.005*s['allocation']);self.assertTrue(app.trade(s,'TD.TO',True));self.assertGreaterEqual(s['cash'],50);self.assertLessEqual(s['positions']['TD.TO']['cost'],.25*s['allocation']);self.assertLess(app.equity(s),1100)
        s['reserve']=s['cash']; self.assertEqual(app.size(s,'RY.TO'),0)
    def test_ticks_exit_and_entry_limit(self):
        class Up:
            def gauss(self,*args): return .05
        s=app.initial();self.assertTrue(app.trade(s,'TD.TO',True)); app.tick(s,now=10,rng=Up());self.assertNotIn('TD.TO',s['positions']);self.assertEqual(s['closed'],1);self.assertGreater(s['realized'],0)
        s['auto']=True;app.tick(s,now=20,rng=Up());self.assertLessEqual(len(s['positions']),3)
    def test_cookie_signed(self):
        s=app.initial(); v=app.encode(s);self.assertEqual(app.decode(v),s);self.assertIsNone(app.decode(v[:-1]+('x' if v[-1]!='x' else 'y')))
        for i in range(15): s['trades'].append(['SHOP.TO','SELL',1,999999.1234,999999.1234]);self.assertLess(len(app.encode(s)),3800)

class WSGITests(unittest.TestCase):
    def call(self,method='GET',cookie='',data=None,path='/synthetic'):
        payload=urlencode(data or {}).encode();result={}
        def start(status,headers): result.update(status=status,headers=dict(headers))
        result['body']=b''.join(app.app({'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_COOKIE':cookie,'CONTENT_LENGTH':str(len(payload)),'wsgi.input':io.BytesIO(payload),'wsgi.url_scheme':'https'},start)).decode()
        return result
    def state(self,r):
        cookie=r['headers']['Set-Cookie'].split(';')[0];return cookie,app.decode(cookie.split('=',1)[1])
    def test_full_flow(self):
        r=self.call();self.assertEqual(r['status'],'200 OK');self.assertIn('QuickTrade V3',r['body']);self.assertIn('10% / 5%',r['body']);cookie,s=self.state(r)
        self.assertIn('Secure',r['headers']['Set-Cookie']);self.assertEqual(self.call('POST',cookie,{'action':'buy','ticker':'TD.TO'})['status'],'403 Forbidden')
        r=self.call('POST',cookie,{'action':'buy','ticker':'TD.TO','csrf':s['csrf']});self.assertEqual(r['status'],'303 See Other');cookie,s=self.state(r);self.assertIn('TD.TO',s['positions']);self.assertLess(s['cash'],1000)
        r=self.call('POST',cookie,{'action':'sell','ticker':'TD.TO','csrf':s['csrf']});cookie,s=self.state(r);self.assertEqual(s['closed'],1);self.assertLess(s['realized'],0)
        r=self.call('POST',cookie,{'action':'toggle','target':'1','stop':'.75','csrf':s['csrf']});cookie,s=self.state(r);self.assertTrue(s['auto']);self.assertIn('setTimeout',self.call(cookie=cookie)['body'])
        r=self.call('POST',cookie,{'action':'reset','csrf':s['csrf']});cookie,s=self.state(r);self.assertEqual(s['cash'],1000);self.assertEqual(s['closed'],0)
        self.assertEqual(self.call(path='/healthz')['body'],'ok')

if __name__=='__main__': unittest.main(verbosity=2)
