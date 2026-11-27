import unittest
from unittest.mock import patch
import strength_concepts as c

class ConceptsTests(unittest.TestCase):
    def test_filter_and_deduplicate(self):
        self.assertEqual(c.topics(['行业1','行业2','行业3','人工智能','人工智能','融资融券','沪股通','浙江','机器人','昨日涨停','基金重仓']),['人工智能','机器人'])
    def test_preserves_technical_order_even_when_concepts_missing(self):
        rows=[{'code':'a','relative':100},{'code':'b','relative':1},{'code':'c','relative':200}]
        cache={'a':{'all_tags':['i','j','k','机器人']},'b':{'all_tags':['i','j','k','机器人','人工智能']}}
        with patch.object(c,'read',return_value=cache),patch.object(c.concept_tags,'_read_cache',return_value={}):
            out=c.enrich(rows)
        self.assertEqual([p['code'] for p in out],['a','b','c'])
        self.assertIsNone(out[-1]['concept_count'])
    def test_excludes_requested_non_themes(self):
        self.assertEqual(c.topics(['行业1','行业2','行业3','高市盈率','题材股','反转股','最近多板','东方财富热股','人工智能']),['人工智能'])
    def test_excludes_style_ownership_and_statistics_keeps_themes(self):
        tags=['中盘股','大盘价值','小盘成长','基金减仓','基金增仓','外资背景','行业龙头','央视50_','高市净率','超级品牌','连续亏损','GDR']
        themes=['长江三角','人工智能','啤酒概念','新零售','并购重组概念']
        self.assertEqual(c.topics(['行业1','行业2','行业3']+tags+themes),themes)

if __name__=='__main__':unittest.main()
