import unittest
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from wave_focus import intraday_start


class IntradayStartTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 10, 10, 1)
        self.stock = SimpleNamespace(price=10.3, updated_at='20261110100100')
        self.signal = {'position_trend': {'stages': {'asof': '20261109', 'trigger_confirm': 10}}}
        bars = [['202611100950', 9.9, 10.05, 10.1, 9.8, 100],
                ['202611100955', 10.05, 10.1, 10.2, 10, 100],
                ['202611101000', 10.1, 10.3, 10.35, 10.05, 150]]
        self.frame = {'trade_context': {'recent_bars': bars, 'stamp': '202611101000', 'vwap': 10.1},
                      'entry_evidence': {'available': True, 'stamp': '202611101000', 'volume_ratio': 1.3}}

    def check(self):
        return intraday_start(self.stock, self.signal, {'signal': {'minute_resonance': {'minute_resonance': {'m5': self.frame}}}}, self.now)

    def test_warning_is_preliminary(self):
        self.assertTrue(self.check()['intraday'])
        self.assertIn('待收盘确认', self.check()['kind'])

    def test_stale_quote(self):
        self.stock.updated_at = '20261110093000'
        self.assertIsNone(self.check())

    def test_price_lost_trigger(self):
        self.stock.price = 9.99
        self.assertIsNone(self.check())

    def test_missing_or_weak_evidence(self):
        original = deepcopy(self.frame)
        for mutate in [lambda f: f['trade_context'].update(stamp='202611100955'),
                       lambda f: f['entry_evidence'].update(available=False),
                       lambda f: f['entry_evidence'].update(volume_ratio=1.1),
                       lambda f: f['trade_context']['recent_bars'][-2].__setitem__(2, 9.9),
                       lambda f: f['trade_context']['recent_bars'][-1].__setitem__(5, 100)]:
            self.frame = deepcopy(original)
            mutate(self.frame)
            self.assertIsNone(self.check())

    def test_stale_daily_or_existing_cycle(self):
        self.signal['position_trend']['stages']['asof'] = '20261106'
        self.assertIsNone(self.check())
        self.signal['position_trend']['stages']['asof'] = '20261109'
        self.signal['wave_focus'] = {'cycle': {'state': '反弹延续'}}
        self.assertIsNone(self.check())


if __name__ == '__main__':
    unittest.main()
