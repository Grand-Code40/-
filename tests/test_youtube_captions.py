import io
import json
import unittest
from unittest.mock import Mock, patch

import whisper_asr
import youtube_input


class YouTubeCaptionTests(unittest.TestCase):
    def test_original_audio_language_and_manual_before_automatic(self):
        info = {'language': 'en-US', 'duration': 25,
                'subtitles': {'en': [{'ext':'json3', 'url':'https://example/manual'}]},
                'automatic_captions': {'en-US-orig':[{'ext':'json3','url':'https://example/auto'}]}}
        downloader = Mock()
        payload = {'events':[{'tStartMs':2000,'dDurationMs':2400,
                              'segs':[{'utf8':'Good '}, {'utf8':'morning'}]}]}
        downloader.urlopen.return_value = io.BytesIO(json.dumps(payload).encode())
        result = youtube_input.fetch_captions(downloader, info)
        downloader.urlopen.assert_called_once_with('https://example/manual')
        self.assertEqual(result['language'], 'en')
        self.assertEqual(result['segments'], [{'start':2.0,'end':4.4,'text':'Good morning'}])

    def test_empty_and_unavailable_tracks_allow_audio_fallback(self):
        downloader = Mock()
        downloader.urlopen.side_effect = [OSError(), io.BytesIO(b'{"events":[]}')]
        track = [{'ext':'json3','url':'https://example/track'}]
        info = {'language':'ru','duration':100,'subtitles':{'ru':track},
                'automatic_captions':{'ru-orig':[{'ext':'json3','url':'https://example/auto'}]}}
        self.assertIsNone(youtube_input.fetch_captions(downloader, info))
        self.assertEqual(downloader.urlopen.call_count, 2)

    def test_translation_is_not_used_as_original_speech(self):
        info = {'language':'en','automatic_captions':{'en':[{'ext':'json3',
                'url':'https://example/caption?lang=fr&tlang=en'}]}}
        downloader = Mock()
        self.assertIsNone(youtube_input.fetch_captions(downloader, info))
        downloader.urlopen.assert_not_called()

    def test_fast_recognizer_uses_installed_base_and_greedy_decoding(self):
        with patch.object(whisper_asr, 'load_model') as load:
            recognizer = whisper_asr.Recognizer('models', fast=True)
            load.return_value.transcribe.return_value = ([], None)
            recognizer.generate([0]*16000, 'en', emit=lambda **event: None)
            load.assert_called_once_with('models','whisper-base')
            self.assertEqual(load.return_value.transcribe.call_args.kwargs['beam_size'], 1)
            self.assertEqual(recognizer.model_id, whisper_asr.DETECTOR_ID)
