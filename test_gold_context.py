import unittest
from datetime import datetime,timedelta
import gold_context as g

class GoldContextTests(unittest.TestCase):
 def setUp(self): self.at=datetime(2026,10,19,12,tzinfo=g.TZ)
 def test_policy_requires_completed_action(self):
  item=dict(title='FOMC statement',description='The Committee decided to lower the target range for the federal funds rate.',source='fed')
  self.assertEqual(g.interpret(item)[2],'up')
  item['description']='The Committee may lower rates if inflation falls.'
  self.assertEqual(g.interpret(item)[2],'neutral')
  item['description']='The Committee decided to raise the target range.'
  self.assertEqual(g.interpret(item)[2],'down')
 def test_geopolitics_is_not_automatic_buy(self):
  self.assertEqual(g.interpret(dict(title='Ceasefire fails as war escalates',description='',source='world'))[2],'neutral')
 def test_feed_dedup_date_and_link_validation(self):
  def row(title,date,url):return f'<item><title>{title}</title><link>{url}</link><pubDate>{date}</pubDate></item>'
  valid=row('Policy','Mon, 19 Oct 2026 01:00:00 GMT','https://example.com/a')
  xml='<rss><channel>'+valid+valid+row('Future','Tue, 20 Oct 2026 01:00:00 GMT','https://example.com/b')+row('Unsafe','Mon, 19 Oct 2026 01:00:00 GMT','javascript:bad')+'</channel></rss>'
  self.assertEqual(len(g.parse_feed(xml,'fed',self.at)),1)
 def test_rate_missing_and_stale(self):
  self.assertEqual(len(g.parse_rates('observation_date,DFII10\n2026-10-16,1.5\n2026-10-17,.\n')),1)
  rows=[dict(date=f'2026-10-{d:02}',value=2-i*.04) for i,d in enumerate(range(11,17))]
  s={'sources':{'real':{'data':rows,'updated_at':self.at.isoformat()}}}
  self.assertIn('偏利好',g.render(s,self.at))
  s['sources']['real']['error']='Timeout'
  self.assertEqual(g.factors(s,self.at),[])
 def test_empty_is_not_neutral_assessment(self):
  self.assertIn('暂无可确认的新影响',g.render({'sources':{}},self.at))
 def test_untrusted_content_escaped(self):
  item=dict(title='<script>alert(1)</script>',description='<b>x</b>',source='fed',url='https://example.com',date=self.at.isoformat())
  html=g.render({'sources':{'fed':{'data':[item],'updated_at':self.at.isoformat()}}},self.at)
  self.assertNotIn('<script>',html)
 def test_compact_event_factors(self):
  def data(title):
   return {'sources':{'world':{'updated_at':self.at.isoformat(),'data':[dict(title=title,description='',source='world',url='https://example.com',date=self.at.isoformat())]}}}
  self.assertEqual(g.factors(data('Iran conflict escalates'),self.at)[0]['tone'],'up')
  self.assertEqual(g.factors(data('Iran ceasefire takes effect'),self.at)[0]['tone'],'down')
  self.assertEqual(g.factors(data('Iran ceasefire may take effect'),self.at)[0]['tone'],'neutral')
  self.assertEqual(g.factors(data('Putin reportedly suggests summit for Ukraine'),self.at)[0]['tone'],'neutral')
  d=data('Iran conflict escalates');d['sources']['world']['error']='Timeout'
  self.assertEqual(g.factors(d,self.at),[])
  html=g.render(data('Iran conflict escalates'),self.at)
  self.assertNotIn('<a ',html);self.assertNotIn('<details',html)
if __name__=='__main__':unittest.main()
