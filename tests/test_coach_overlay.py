import unittest
from coach_overlay import overlay_layout,fit_rect,OverlayMessages


class OverlayTests(unittest.TestCase):
    def test_two_independent_areas_fit_and_do_not_overlap(self):
        for scale in (1,1.25,1.5):
            a,b=overlay_layout((0,0,1280,720),scale)
            self.assertLess(a[1]+a[3],b[1]);self.assertLessEqual(b[0]+b[2],1280)
            self.assertLessEqual(b[1]+b[3],720)

    def test_missing_monitor_restores_visible_position(self):
        x,y,w,h=fit_rect((5000,-200,326,200),(0,0,1280,720))
        self.assertGreaterEqual(x,0);self.assertGreaterEqual(y,0);self.assertLessEqual(x+w,1280)

    def test_acknowledge_only_affects_two_messages(self):
        messages=OverlayMessages()
        for i in range(8):messages.add(dict(question=str(i)))
        self.assertEqual(len(messages.items),2)
        messages.acknowledge();self.assertEqual(len(messages.items),2)
        self.assertTrue(messages.read)

    def test_topic_change_discards_old_question_but_preserves_same_topic(self):
        messages=OverlayMessages();messages.select_problem('p1')
        messages.add(dict(question='Как переносили теги?'))
        messages.select_problem('p1');self.assertEqual(len(messages.items),1)
        messages.select_problem('p2');self.assertEqual(messages.items,[])
