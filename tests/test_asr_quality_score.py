"""Sanity checks for the independent public-reference evaluation."""
import unittest
import hashlib

from experiments.asr_quality.score import aggregate, compare, normalize, validated_privacy, validate_recognition


class ReferenceScoringTests(unittest.TestCase):
    def test_orthographic_normalization_keeps_content(self):
        self.assertEqual(normalize('Ёж, ДОМ! 42 — по-русски.'), 'еж дом 42 по русски')
        self.assertEqual(compare('Ёж, ДОМ!', 'еж дом')['wer'], 0)

    def test_known_substitution_deletion_and_insertion(self):
        result = compare('раз два три четыре', 'раз два пять четыре шесть')
        self.assertEqual((result['substitutions'], result['deletions'], result['insertions']), (1, 0, 1))
        self.assertEqual(result['wer'], .5)
        missing = compare('раз два три четыре', 'раз три четыре')
        self.assertEqual(missing['deletions'], 1)

    def test_corpus_score_is_weighted_by_reference_words(self):
        small = compare('один', 'другой')
        large = compare('а б в г д е ж з и', 'а б в г д е ж з и')
        self.assertEqual(aggregate([small, large])['wer'], .1)

    def test_word_breaks_remain_visible_even_if_characters_unchanged(self):
        result = compare('автоматизация', 'авто матизация')
        self.assertEqual(result['cer'], 0)
        self.assertGreater(result['wer'], 0)

    def test_empty_hypothesis_is_all_deletions(self):
        result = compare('три важных слова', '')
        self.assertEqual(result['deletions'], 3)
        self.assertEqual(result['wer'], 1)

    def test_empty_reference_does_not_claim_zero_error(self):
        result = compare('', 'лишний текст')
        self.assertIsNone(result['wer'])
        self.assertEqual(result['insertions'], 2)

    def test_privacy_must_belong_to_exact_recognition_run(self):
        privacy = {'complete': True, 'recognition_sha256': hashlib.sha256(b'old run').hexdigest(),
                   'samples': [{'id': 'a', 'text': 'stale text'}]}
        with self.assertRaisesRegex(ValueError, 'recognition'):
            validated_privacy(privacy, b'new run', {'a'})

    def test_privacy_cannot_silently_include_or_miss_samples(self):
        privacy = {'complete': True, 'recognition_sha256': hashlib.sha256(b'run').hexdigest(),
                   'samples': [{'id': 'a'}, {'id': 'b'}]}
        with self.assertRaisesRegex(ValueError, 'sample'):
            validated_privacy(privacy, b'run', {'a'})
        self.assertEqual(set(validated_privacy(privacy, b'run', {'a', 'b'})), {'a', 'b'})

    def test_partial_privacy_is_not_a_completed_benchmark(self):
        privacy = {'complete': False, 'recognition_sha256': hashlib.sha256(b'run').hexdigest(), 'samples': []}
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            validated_privacy(privacy, b'run', set())

    def test_recognition_checkpoint_cannot_be_published_as_complete(self):
        report = {'complete': False, 'requested_sample_ids': ['a', 'b'],
                  'samples': [{'id': 'a'}], 'failures': []}
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            validate_recognition(report)
        report['complete'] = True
        with self.assertRaisesRegex(ValueError, 'sample'):
            validate_recognition(report)
        report['failures'] = [{'id': 'b', 'type': 'RuntimeError'}]
        validate_recognition(report)


if __name__ == '__main__':
    unittest.main()
