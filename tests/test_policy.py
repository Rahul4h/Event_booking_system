from datetime import datetime,timedelta,timezone
import unittest
from app.policies import refund_percent,refund_amount


class RefundPolicyTests(unittest.TestCase):
 def test_refund_tiers_and_event_day(self):
  bought=datetime(2026,1,1,10,tzinfo=timezone.utc);event=datetime(2026,1,3,10,tzinfo=timezone.utc)
  self.assertEqual(refund_percent(bought,event,bought+timedelta(hours=6)),90)
  self.assertEqual(refund_percent(bought,event,bought+timedelta(hours=6,seconds=1)),70)
  self.assertEqual(refund_percent(bought,event,event),0)
 def test_refund_amount_uses_integer_minor_units(self):
  self.assertEqual(refund_amount(1001,90),900)
  with self.assertRaises(ValueError):refund_amount(-1,90)
