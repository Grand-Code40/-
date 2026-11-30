import json
from pathlib import Path
import tempfile
import unittest

from pipeline import HOME
from transcribe import write_outputs


class TextOutputTests(unittest.TestCase):
    def export(self, segments, timestamps=False):
        with tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='text-test-') as scratch:
            folder=Path(scratch)
            metadata={'status':'complete','anonymized':True}
            if timestamps is not None:
                metadata['text_timestamps']=timestamps
            write_outputs(folder,segments,metadata)
            return ((folder/'transcript.txt').read_text(encoding='utf-8-sig'),
                    (folder/'transcript.srt').read_text(encoding='utf-8-sig'),
                    json.loads((folder/'transcript.json').read_text(encoding='utf-8')))

    def test_plain_text_has_paragraphs_and_preserves_masks_and_words(self):
        first='Меня зовут [ИМЯ_1]. '+('Мы обсудили задачи и согласовали порядок работы. '*4).strip()
        segments=[{'start':0.0,'end':15.0,'text':first},
                  {'start':15.0,'end':17.0,'text':'Задача понятна.'},
                  {'start':21.0,'end':26.0,'text':'Следующая тема — планы на завтра.'}]
        text,srt,payload=self.export(segments)
        self.assertNotRegex(text,r'\d\d:\d\d:\d\d')
        self.assertIn('Задача понятна.\n\nСледующая тема',text)
        self.assertEqual(text.split(),' '.join(s['text'] for s in segments).split())
        self.assertIn('[ИМЯ_1]',text)
        self.assertIn('00:00:21,000 --> 00:00:26,000',srt)
        self.assertEqual(payload['segments'],segments)

    def test_long_unpunctuated_speech_is_split_without_losing_words(self):
        original=('обсуждение планирование [ДАННЫЕ_1] '*180).strip()
        text,_,_=self.export([{'start':0.0,'end':180.0,'text':original}])
        paragraphs=text.strip().split('\n\n')
        self.assertGreater(len(paragraphs),3)
        self.assertLessEqual(max(map(len,paragraphs)),700)
        self.assertEqual(text.split(),original.split())

    def test_long_sentences_use_sentence_boundaries_when_available(self):
        sentence='Это предложение о планах и задачах на следующий рабочий день.'
        original=' '.join([sentence]*40)
        text,_,_=self.export([{'start':0.0,'end':120.0,'text':original}])
        paragraphs=text.strip().split('\n\n')
        self.assertGreater(len(paragraphs),2)
        self.assertTrue(all(p.endswith('.') for p in paragraphs))
        self.assertEqual(text.split(),original.split())

    def test_default_keeps_original_timestamps(self):
        text,_,_=self.export([{'start':300.0,'end':305.5,'text':'Готовый текст.'}],timestamps=None)
        self.assertEqual(text,'[00:05:00.000 --> 00:05:05.500] Готовый текст.\n')

    def test_empty_plain_result_explains_that_no_speech_was_detected(self):
        text,_,payload=self.export([])
        self.assertEqual(text,'Речь не обнаружена.\n')
        self.assertEqual(payload['segments'],[])

    def test_dialogue_changes_paragraph_and_timestamp_exports_keep_labels(self):
        segments = [{'start': 300, 'end': 302, 'text': 'Добрый день.', 'speaker': 1},
                    {'start': 302, 'end': 304, 'text': 'Это [ИМЯ_1].', 'speaker': 1},
                    {'start': 304, 'end': 305, 'text': 'Здравствуйте.', 'speaker': 2},
                    {'start': 305, 'end': 306, 'text': 'Одновременная речь.', 'speaker': None}]
        plain, srt, _ = self.export(segments)
        timed, _, _ = self.export(segments, timestamps=True)
        self.assertEqual(plain, 'Спикер 1: Добрый день. Это [ИМЯ_1].\n\nСпикер 2: Здравствуйте.\n\nСпикер ?: Одновременная речь.\n')
        self.assertIn('00:05:04,000 --> 00:05:05,000\nСпикер 2: Здравствуйте.', srt)
        self.assertIn('[00:05:00.000 --> 00:05:02.000] Спикер 1: Добрый день.', timed)


if __name__=='__main__':
    unittest.main()
