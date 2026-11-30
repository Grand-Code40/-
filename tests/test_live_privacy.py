import unittest
from coach_types import RawSegment
from live_privacy import StreamingPrivacy
from privacy import mask_segments, ReplacementMap


class Detector:
    def anonymize(self,segments,*,replacements=None):
        import re
        text='\n'.join(s['text'] for s in segments)
        spans=[dict(start=m.start(),end=m.end(),label='PERSON') for m in re.finditer('Иван Петров',text)]
        return mask_segments(segments,spans,replacements=replacements)


class LivePrivacyTests(unittest.TestCase):
    def test_safe_entity_labels_survive_supplemental_regex_on_second_pass(self):
        privacy=StreamingPrivacy('s',Detector())
        text='Телефон [ТЕЛЕФОН_1], почта [ПОЧТА_2], [ИМЯ_1].'
        self.assertEqual(privacy.sanitize_text(text),text)

    def raw(self,text,identity='1',source='mic'):
        return RawSegment('s',identity,source,0,1000,text)

    def test_phone_split_across_segments_never_leaks(self):
        privacy=StreamingPrivacy('s',Detector())
        self.assertEqual(privacy.push(self.raw('Телефон +7 999')),[])
        output=privacy.push(self.raw('123 45 67. Иван Петров','2'))+privacy.flush(final=True)
        text=' '.join(s.text for s in output)
        for value in ['999','123 45 67','Иван Петров']:self.assertNotIn(value,text)

    def test_entity_label_stays_stable(self):
        privacy=StreamingPrivacy('s',Detector())
        self.assertEqual(privacy.sanitize_text('Иван Петров'),privacy.sanitize_text('Иван Петров'))

    def test_failure_emits_no_safe_segment(self):
        class Broken:
            def anonymize(self,*args,**kwargs):raise RuntimeError('secret raw text')
        privacy=StreamingPrivacy('s',Broken())
        privacy.push(self.raw('Иван Петров'))
        with self.assertRaises(RuntimeError):privacy.flush(final=True)

    def test_final_tail_filtered_and_reset_discards_mapping(self):
        privacy=StreamingPrivacy('s',Detector());privacy.push(self.raw('Иван Петров'))
        self.assertEqual(privacy.flush(final=True)[0].text,'[ИМЯ_1]')
        privacy.close();self.assertFalse(privacy.replacements.mapping)

    def test_preparation_and_output_phone_email_filtered(self):
        privacy=StreamingPrivacy('s',Detector())
        text=privacy.sanitize_text('Иван Петров test@example.com +7 (999) 123-45-67')
        self.assertNotIn('example.com',text);self.assertNotIn('999',text)

    def test_phone_across_three_fragments_keeps_tail(self):
        privacy=StreamingPrivacy('s',Detector());out=[]
        for i,text in enumerate(['Телефон +7 999','123','45 67. Это всё.']):
            out+=privacy.push(self.raw(text,str(i)))
        out+=privacy.flush(final=True)
        text=' '.join(s.text for s in out)
        for part in ['999','123','45 67']:self.assertNotIn(part,text)

    def test_idle_flush_holds_incomplete_phone_until_next_fragment(self):
        privacy=StreamingPrivacy('s',Detector())
        privacy.push(self.raw('Телефон +7 999'))
        self.assertEqual(privacy.flush(final=False),[])
        out=privacy.push(self.raw('123 45 67. Спасибо.','2'))+privacy.flush(final=True)
        self.assertNotIn('999',' '.join(s.text for s in out))
        self.assertNotIn('123 45 67',' '.join(s.text for s in out))

    def test_stop_masks_incomplete_structured_identifiers(self):
        for raw in ('Телефон +7 999','Почта test@exa'):
            privacy=StreamingPrivacy('s',Detector());privacy.push(self.raw(raw))
            safe=privacy.flush(final=True)[0].text
            self.assertNotIn('999',safe);self.assertNotIn('test@exa',safe)
