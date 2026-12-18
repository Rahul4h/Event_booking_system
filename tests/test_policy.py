import unittest
from datetime import datetime,timedelta,timezone
from app.main import refund_percent,remaining_capacity
class TicketLogicTests(unittest.TestCase):
 def test_inventory_remaining(self): self.assertEqual(remaining_capacity(50,50),0)
 def test_inventory_never_negative(self): self.assertEqual(remaining_capacity(50,53),0)
 def test_refund_within_six_hours(self):
  t=datetime(2026,1,1,tzinfo=timezone.utc);self.assertEqual(refund_percent(t,t+timedelta(days=2),t+timedelta(hours=5)),90)
 def test_refund_after_six_hours(self):
  t=datetime(2026,1,1,tzinfo=timezone.utc);self.assertEqual(refund_percent(t,t+timedelta(days=2),t+timedelta(hours=7)),70)
 def test_refund_on_event_day(self):
  t=datetime(2026,1,1,tzinfo=timezone.utc);self.assertEqual(refund_percent(t,t+timedelta(days=2),t+timedelta(days=2)),0)
if __name__=='__main__':unittest.main()
