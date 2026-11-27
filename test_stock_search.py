import unittest,tempfile,threading,urllib.request,urllib.parse,urllib.error
from pathlib import Path
from unittest.mock import patch
import app,stock_search
class Search(unittest.TestCase):
 def test_exact_partial_and_spaces(self):
  self.assertEqual(stock_search.resolve('贵州茅台')['code'],'600519')
  self.assertIn('600519',[r['code'] for r in stock_search.search('茅台')])
  self.assertEqual(stock_search.resolve(' 贵州 茅台 ')['code'],'600519')
 def test_no_arbitrary_partial_resolution(self):
  with self.assertRaises(ValueError):stock_search.resolve('银行')
  with self.assertRaises(ValueError):stock_search.resolve('不存在的股票xyz')
 def test_mainboard(self):
  self.assertEqual(stock_search.search('688'),[])
  self.assertEqual(stock_search.search('300'),[])
 def test_name_add_duplicate_and_invalid(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(app,'DATA_FILE',Path(tmp)/'stocks.csv'):
   app.save_stocks(app.DATA_FILE,[])
   server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
   thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
   class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None
   opener=urllib.request.build_opener(NoRedirect)
   def post(name):
    try:opener.open('http://127.0.0.1:'+str(server.server_port)+'/api/add',data=urllib.parse.urlencode({'name':name,'code':''}).encode(),timeout=5)
    except urllib.error.HTTPError as e:return e.code
   try:
    self.assertEqual(post('贵州茅台'),303)
    rows=app.load_stocks(app.DATA_FILE);self.assertEqual(len(rows),1);self.assertEqual(rows[0].code,'600519')
    self.assertEqual(post('贵州茅台'),409)
    self.assertEqual(post('银行'),400)
    self.assertEqual(len(app.load_stocks(app.DATA_FILE)),1)
   finally:server.shutdown();server.server_close()
if __name__=='__main__':unittest.main()
