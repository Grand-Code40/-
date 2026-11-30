import importlib.util
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

SPEC = importlib.util.find_spec('privacy')
if SPEC:
    import privacy


class PrivacyTests(unittest.TestCase):
    def test_module_available(self):
        self.assertIsNotNone(SPEC, 'Privacy integration is not implemented')

    @unittest.skipUnless(SPEC, 'module not implemented')
    def test_overlap_and_cross_segment_name(self):
        segments = [{'start': 300.0, 'end': 302.0, 'text': 'Клиент Иван'},
                    {'start': 302.0, 'end': 305.0, 'text': 'Петров, звоните Ивану.'}]
        text = '\n'.join(s['text'] for s in segments)
        first = text.index('Иван')
        end = text.index(',')
        spans = [{'start': first, 'end': end, 'label': 'PERSON'},
                 {'start': first, 'end': end, 'label': 'PII'}]
        result, count = privacy.mask_segments(segments, spans)
        self.assertEqual(count, 1)
        self.assertNotIn('Петров', '\n'.join(s['text'] for s in result))
        self.assertEqual(result[0]['text'], 'Клиент [ИМЯ_1]')
        self.assertEqual(result[1]['text'], '[ИМЯ_1], звоните Ивану.')
        self.assertEqual([(s['start'], s['end']) for s in result], [(300.0, 302.0), (302.0, 305.0)])

    @unittest.skipUnless(SPEC, 'module not implemented')
    def test_same_entity_keeps_placeholder(self):
        text = 'Иван написал. Иван ответил.'
        result, count = privacy.mask_segments([{'start':0,'end':5,'text':text}],
            [{'start':0,'end':4,'label':'PERSON'}, {'start':14,'end':18,'label':'PERSON'}])
        self.assertEqual(result[0]['text'], '[ИМЯ_1] написал. [ИМЯ_1] ответил.')
        self.assertEqual(count, 2)

    @unittest.skipUnless(SPEC, 'module not implemented')
    def test_windows_cover_unicode_with_context(self):
        text = 'Иван Петров ' * 50
        offsets = [(i, i + 1) for i in range(len(text))]
        windows = list(privacy.token_windows(text, offsets, core=50, context=12))
        self.assertEqual(windows[0][0], 0)
        self.assertEqual(windows[-1][1], len(text))
        self.assertTrue(all(b[0] < a[1] for a,b in zip(windows, windows[1:])))
        self.assertTrue(all(end-start <= 74 for start,end in windows))

    @unittest.skipUnless(SPEC, 'module not implemented')
    def test_invalid_spans_fail_instead_of_publishing(self):
        with self.assertRaises(ValueError):
            privacy.mask_segments([{'start':0,'end':1,'text':'Иван'}], [{'start':0,'end':99,'label':'PERSON'}])

    def test_speaker_labels_survive_masking_but_names_and_metadata_never_do(self):
        segments = [{'start': 0, 'end': 1, 'text': 'Иван', 'speaker': 2, 'private': 'secret'},
                    {'start': 1, 'end': 2, 'text': 'Ответ.', 'speaker': 'Пётр'},
                    {'start': 2, 'end': 3, 'text': 'Да.', 'speaker': None}]
        actual, _ = privacy.mask_segments(segments, [{'start': 0, 'end': 4, 'label': 'PERSON'}])
        self.assertEqual(actual, [
            {'start': 0, 'end': 1, 'text': '[ИМЯ_1]', 'speaker': 2},
            {'start': 1, 'end': 2, 'text': 'Ответ.', 'speaker': None},
            {'start': 2, 'end': 3, 'text': 'Да.', 'speaker': None}])

    def test_english_filter_preserves_ordinary_words_and_masks_contacts(self):
        text = 'Our country. Jane Doe: jane.doe@example.com'

        def entity(value, confidence):
            start = text.index(value)
            return {'start':start, 'end':start+len(value), 'confidence':confidence}

        detector = privacy.Metrika.__new__(privacy.Metrika)
        detector.emit = lambda **event: None
        detector.kinds = privacy.ENGLISH_KINDS
        detector.torch = SimpleNamespace(inference_mode=nullcontext)
        detector.tokenizer = lambda *_args, **_kwargs: {'offset_mapping':[(0, len(text))]}
        detector.model = SimpleNamespace(extract_entities=lambda *_args, **_kwargs: {'entities':{
            'country':[entity('country', .84)], 'full_name':[entity('Jane Doe', .99)],
            'email':[entity('jane.doe@example.com', .99)],
        }})
        result, count = detector.anonymize([{'start':0, 'end':1, 'text':text}])
        self.assertEqual(count, 2)
        self.assertEqual(result[0]['text'], 'Our country. [ИМЯ_1]: [ПОЧТА_1]')


if __name__ == '__main__':
    unittest.main()
