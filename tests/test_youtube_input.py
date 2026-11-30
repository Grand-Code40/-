import json
import ctypes
import os
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pipeline import Cancelled, JobControl, RUNS
import youtube_input as youtube


class YouTubeUrlTests(unittest.TestCase):
    def test_normalizes_one_video_and_discards_tracking_and_playlist_parameters(self):
        expected = 'https://www.youtube.com/watch?v=BaW_jenozKc'
        for url in ('https://youtu.be/BaW_jenozKc?si=private-tracking',
                    ' https://www.youtube.com/watch?v=BaW_jenozKc&list=PLsecret&index=4 ',
                    'youtube.com/shorts/BaW_jenozKc',
                    'https://m.youtube.com/watch?v=BaW_jenozKc#t=15',
                    'https://www.youtube.com/live/BaW_jenozKc'):
            with self.subTest(url=url):
                self.assertEqual(youtube.canonical_url(url), expected)

    def test_rejects_nonvideo_sites_credentials_ports_and_injection(self):
        for url in ('', 'https://example.com/watch?v=BaW_jenozKc',
                    'https://youtube.com.evil.test/watch?v=BaW_jenozKc',
                    'https://youtube.com@evil.test/watch?v=BaW_jenozKc',
                    'https://evil@youtube.com/watch?v=BaW_jenozKc',
                    'https://youtube.com:8080/watch?v=BaW_jenozKc',
                    'file:///C:/private', 'ftp://youtube.com/watch?v=BaW_jenozKc',
                    'https://youtube.com/playlist?list=PLsecret',
                    'https://youtube.com/@channel/videos',
                    'https://youtu.be/BaW_jenozKc/another',
                    'https://youtube.com/watch?v=BaW_jenozKc&v=aqz-KE-bpKQ',
                    'https://youtube.com/watch?v=BaW_jenozKc\n--exec=bad',
                    'https://youtu.be/../../private', '--exec=calc.exe',
                    'https://youtube.com\\@evil.test/watch?v=BaW_jenozKc'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                youtube.canonical_url(url)


class YouTubeDownloadTests(unittest.TestCase):
    def setUp(self):
        base = RUNS/'youtube-audio-only-2026-11-02'/'temp'
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=base, prefix='test-')
        self.home = Path(self.tmp.name)
        self.settings = youtube.DownloadSettings(home=self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def completed_worker(self, command, env, cancel, emit):
        self.assertNotIn('https://', ' '.join(command))
        request_path = Path(command[-1])
        self.assertTrue(request_path.is_relative_to(self.home/'temp'))
        self.assertTrue(Path(env['TEMP']).is_relative_to(self.home/'temp'))
        request = json.loads(request_path.read_text(encoding='utf-8'))
        self.assertEqual(request['url'], 'https://www.youtube.com/watch?v=BaW_jenozKc')
        (request_path.parent/'YouTube_BaW_jenozKc.m4a').write_bytes(b'compressed audio')
        emit({'stage':'youtube_downloading', 'downloaded_bytes':11, 'total_bytes':11})

    def assert_no_media(self):
        self.assertEqual(list((self.home/'temp').iterdir()), [])
        self.assertFalse((self.home/'downloads').exists())
        self.assertEqual(list(self.home.rglob('*.*')), [])

    def test_audio_exists_only_inside_context_without_persistent_provenance_or_media(self):
        events = []
        control = JobControl()
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=self.completed_worker):
            with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc?si=secret',
                    settings=self.settings, cancel=control, emit=events.append) as path:
                self.assertTrue(path.is_relative_to(self.home/'temp'))
                self.assertEqual(path.name, 'YouTube_BaW_jenozKc.m4a')
                self.assertEqual(path.read_bytes(), b'compressed audio')
                self.assertFalse(path.with_name('source.json').exists())
                self.assertFalse(control.published)
        self.assertNotIn('https://', json.dumps(events))
        self.assertFalse(path.exists())
        self.assertTrue(control.set())
        self.assert_no_media()

    def test_caller_can_unlink_audio_immediately_after_asr(self):
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=self.completed_worker):
            with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=self.settings) as path:
                path.unlink()
                self.assertFalse(path.exists())
        self.assert_no_media()

    def test_caller_failure_after_download_deletes_audio(self):
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=self.completed_worker):
            with self.assertRaisesRegex(RuntimeError, 'ASR failed'):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=self.settings) as path:
                    self.assertTrue(path.is_file())
                    raise RuntimeError('ASR failed')
        self.assert_no_media()

    def test_cancel_after_download_remains_effective_and_removes_audio(self):
        control = JobControl()
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=self.completed_worker):
            with self.assertRaises(Cancelled):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc',settings=self.settings,cancel=control) as path:
                    self.assertTrue(path.is_file())
                    self.assertTrue(control.set())
        self.assert_no_media()

    def test_cancel_before_start_creates_no_raw_files(self):
        control = JobControl()
        control.set()
        with self.assertRaises(Cancelled), patch.object(youtube, 'run_stage',side_effect=AssertionError('cancelled start')):
            with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc',settings=self.settings,cancel=control):
                self.fail('Cancelled context yielded audio')
        self.assertEqual(list(self.home.iterdir()), [])

    def test_cancellation_deletes_partial_media_and_does_not_publish(self):
        control = JobControl()
        def interrupted(command, env, cancel, emit):
            (Path(command[-1]).parent/'audio.m4a.part').write_bytes(b'partial')
            cancel.set()
            raise Cancelled()
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=interrupted):
            with self.assertRaises(Cancelled):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=self.settings, cancel=control):
                    self.fail('Interrupted download yielded audio')
        self.assert_no_media()

    def test_cancel_after_worker_exits_but_before_yield_removes_audio(self):
        control = JobControl()
        def completed_then_cancelled(*args):
            self.completed_worker(*args)
            control.set()
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=completed_then_cancelled):
            with self.assertRaises(Cancelled):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=self.settings, cancel=control):
                    self.fail('Cancelled download yielded audio')
        self.assert_no_media()

    def test_failed_worker_never_publishes_media(self):
        def failed(command, *args):
            (Path(command[-1]).parent/'audio.m4a.part').write_bytes(b'partial')
            raise RuntimeError('Нет связи с YouTube.')
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=failed):
            with self.assertRaisesRegex(RuntimeError, 'YouTube'):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=self.settings):
                    self.fail('Failed download yielded audio')
        self.assert_no_media()

    def test_rejects_storage_outside_d_before_starting_worker(self):
        settings = youtube.DownloadSettings(home=Path(__file__).resolve().parent)
        with self.assertRaisesRegex(ValueError, 'D:'), patch.object(youtube, 'run_stage') as stage:
            with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc', settings=settings):
                self.fail('Invalid storage yielded audio')
        stage.assert_not_called()

    def test_options_allow_only_one_video_without_browser_or_remote_components(self):
        options = youtube.downloader_options(self.home, self.settings, lambda event: None)
        self.assertTrue(options['noplaylist'])
        self.assertEqual(options['allowed_extractors'], ['youtube'])
        self.assertFalse(options['cachedir'])
        self.assertFalse(options['remote_components'])
        self.assertFalse(options.get('cookiesfrombrowser'))
        self.assertFalse(options.get('cookiefile'))
        self.assertFalse(options.get('usenetrc'))
        self.assertEqual(options['js_runtimes']['node']['path'], str(self.settings.node))
        self.assertEqual(options['paths']['temp'], str(self.home))
        self.assertEqual(options['format'], 'bestaudio[ext=m4a]/bestaudio')
        self.assertNotIn('merge_output_format', options)
        self.assertFalse(options.get('writeinfojson'))
        self.assertFalse(options.get('writethumbnail'))

    def test_live_private_and_paid_videos_are_rejected(self):
        options = youtube.downloader_options(self.home, self.settings, lambda event: None)
        accept = options['match_filter']
        for info in ({'live_status':'is_live'}, {'live_status':'is_upcoming'},
                     {'availability':'private'}, {'availability':'premium_only'},
                     {'availability':'subscriber_only'}, {'availability':'needs_auth'}):
            with self.subTest(info=info):
                self.assertTrue(accept(info, incomplete=False))
        self.assertIsNone(accept({'availability':'public','live_status':'not_live','vcodec':'none','acodec':'mp4a.40.2'}, incomplete=False))

    def test_selected_video_or_missing_audio_is_rejected_before_downloading(self):
        accept = youtube.downloader_options(self.home, self.settings, lambda event: None)['match_filter']
        for info in ({'vcodec':'avc1','acodec':'mp4a.40.2'}, {'vcodec':'none','acodec':'none'},
                     {'vcodec':'none'}, {'acodec':'opus'}, {'vcodec':'none','acodec':'unknown'},
                     {'vcodec':'none','acodec':'opus','requested_formats':[{'vcodec':'vp9','acodec':'none'}]}):
            with self.subTest(info=info):
                self.assertEqual(accept(info, incomplete=False), 'AUDIO_ONLY_REQUIRED')
        # yt-dlp inspects incomplete video metadata before selecting its audio format.
        self.assertIsNone(accept({'availability':'public'}, incomplete=True))

    def test_progress_emits_counters_only_and_handles_unknown_size(self):
        events = []
        options = youtube.downloader_options(self.home, self.settings, events.append)
        hook = options['progress_hooks'][0]
        hook({'status':'downloading','downloaded_bytes':100,'total_bytes':200,
              'filename':'private name','info_dict':{'webpage_url':'https://private'}})
        hook({'status':'downloading','downloaded_bytes':150})
        hook({'status':'finished','downloaded_bytes':200,'total_bytes':200})
        self.assertEqual(events[0], {'stage':'youtube_downloading','downloaded_bytes':100,'total_bytes':200})
        self.assertNotIn('total_bytes', events[1])
        self.assertEqual(events[-1]['stage'], 'youtube_preparing')
        self.assertNotIn('private', json.dumps(events))

    def test_user_errors_never_echo_raw_url_or_downloader_output(self):
        for detail in ('ERROR: https://youtube.com/watch?v=secret Sign in to confirm you’re not a bot',
                       'ERROR: Video unavailable https://secret.example',
                       'ERROR: [WinError 112] There is not enough space on the disk',
                       'ERROR: HTTP Error 403: Forbidden https://private',
                       'unexpected https://private full raw info'):
            message = youtube.safe_download_error(detail)
            self.assertNotIn('https://', message)
            self.assertNotIn('secret', message)
            self.assertTrue(message)

    def test_worker_preserves_compressed_audio_without_reencoding(self):
        job = self.home
        request = job/'request.json'
        request.write_text(json.dumps({'url':'https://youtu.be/BaW_jenozKc',
            'runtime':str(self.settings.runtime),'ffmpeg':str(self.settings.ffmpeg)}))
        class Downloader:
            def __init__(self, options):
                self.hooks = list(options['post_hooks'])
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, url, download):
                source = job/'download.m4a'
                source.write_bytes(b'compressed AAC')
                for hook in self.hooks:
                    hook(str(source))
                return {'id':'BaW_jenozKc','vcodec':'none','acodec':'mp4a.40.2'}
        with patch.dict('sys.modules', {'yt_dlp':SimpleNamespace(YoutubeDL=Downloader),
                'yt_dlp.globals':SimpleNamespace(plugin_dirs=SimpleNamespace(value=['default']))}):
            youtube._download_in_worker(request, lambda event: None)
        self.assertEqual((job/'YouTube_BaW_jenozKc.m4a').read_bytes(), b'compressed AAC')
        self.assertFalse((job/'download.m4a').exists())

    def test_caption_first_worker_downloads_audio_only_when_no_caption_is_usable(self):
        request = self.home/'request.json'
        request.write_text(json.dumps({'url':'https://youtu.be/BaW_jenozKc',
            'runtime':str(self.settings.runtime), 'ffmpeg':str(self.settings.ffmpeg),
            'prefer_captions':True}))
        job = self.home
        for captions in ({'segments':[{'text':'Example'}]}, None):
            with self.subTest(captions=bool(captions)):
                calls = []
                class Downloader:
                    def __init__(self, options): self.hooks = options['post_hooks']
                    def __enter__(self): return self
                    def __exit__(self, *args): pass
                    def extract_info(self, url, download):
                        calls.append(download)
                        if download:
                            source = job/'download.m4a'
                            source.write_bytes(b'audio')
                            for hook in self.hooks: hook(str(source))
                        return {'vcodec':'none','acodec':'aac'}
                with patch.dict('sys.modules', {'yt_dlp':SimpleNamespace(YoutubeDL=Downloader),
                        'yt_dlp.globals':SimpleNamespace(plugin_dirs=SimpleNamespace(value=[]))}), \
                     patch.object(youtube, 'fetch_captions', return_value=captions):
                    youtube._download_in_worker(request, lambda event: None)
                self.assertEqual(calls, [False] if captions else [False, True])
                result, = job.glob('YouTube_*')
                self.assertEqual(result.suffix, '.json' if captions else '.m4a')
                result.unlink()

    def test_worker_explains_live_video_rejection_after_extractor_filter(self):
        request = self.home/'request.json'
        request.write_text(json.dumps({'url':'https://youtu.be/BaW_jenozKc',
            'runtime':str(self.settings.runtime),'ffmpeg':str(self.settings.ffmpeg)}))
        class Downloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, url, download):
                return {'id':'BaW_jenozKc','live_status':'is_live'}
        with patch.dict('sys.modules', {'yt_dlp':SimpleNamespace(YoutubeDL=Downloader),
                'yt_dlp.globals':SimpleNamespace(plugin_dirs=SimpleNamespace(value=['default']))}):
            with self.assertRaisesRegex(RuntimeError, 'LIVE_VIDEO_UNSUPPORTED'):
                youtube._download_in_worker(request, lambda event: None)

    def test_worker_accepts_audio_only_webm_without_reencoding(self):
        request = self.home/'request.json'
        request.write_text(json.dumps({'url':'https://youtu.be/BaW_jenozKc',
            'runtime':str(self.settings.runtime),'ffmpeg':str(self.settings.ffmpeg)}))
        job = self.home
        class Downloader:
            def __init__(self, options): self.hooks = options['post_hooks']
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, url, download):
                source = job/'download.webm'
                source.write_bytes(b'compressed Opus')
                for hook in self.hooks: hook(str(source))
                return {'id':'BaW_jenozKc','vcodec':'none','acodec':'opus'}
        with patch.dict('sys.modules', {'yt_dlp':SimpleNamespace(YoutubeDL=Downloader),
                'yt_dlp.globals':SimpleNamespace(plugin_dirs=SimpleNamespace(value=['default']))}):
            youtube._download_in_worker(request, lambda event: None)
        self.assertEqual((job/'YouTube_BaW_jenozKc.webm').read_bytes(), b'compressed Opus')

    def test_worker_rejects_unsafe_suffix_and_video_metadata(self):
        for suffix, video_codec in (('.exe','none'),('.mp4','avc1'),('.webm','vp9')):
            with self.subTest(suffix=suffix,codec=video_codec):
                request = self.home/'request.json'
                request.write_text(json.dumps({'url':'https://youtu.be/BaW_jenozKc',
                    'runtime':str(self.settings.runtime),'ffmpeg':str(self.settings.ffmpeg)}))
                job = self.home
                class Downloader:
                    def __init__(self, options): self.hooks = options['post_hooks']
                    def __enter__(self): return self
                    def __exit__(self, *args): pass
                    def extract_info(self, url, download):
                        source = job/('download' + suffix)
                        source.write_bytes(b'unexpected data')
                        for hook in self.hooks: hook(str(source))
                        return {'id':'BaW_jenozKc','vcodec':video_codec,'acodec':'opus'}
                with patch.dict('sys.modules', {'yt_dlp':SimpleNamespace(YoutubeDL=Downloader),
                        'yt_dlp.globals':SimpleNamespace(plugin_dirs=SimpleNamespace(value=['default']))}):
                    with self.assertRaisesRegex(RuntimeError, 'AUDIO_ONLY_REQUIRED'):
                        youtube._download_in_worker(request, lambda event: None)
                self.assertEqual(list(job.glob('YouTube_*')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows process ownership')
    def test_cancellation_kills_downloader_descendants_before_removing_partial_files(self):
        control = JobControl()
        descendants = []
        real_stage = youtube.run_stage
        program = (
            "import subprocess,sys,json; from pathlib import Path; "
            "(Path(sys.argv[1]).parent/'download.m4a.part').write_bytes(b'partial'); "
            "p=subprocess.Popen([sys.executable,'-B','-c','import time; time.sleep(30)']); "
            "print('@@'+json.dumps({'stage':'child','pid':p.pid}),flush=True); "
            "import time; time.sleep(30)"
        )
        def stage(command, env, cancel, emit):
            real_stage([sys.executable,'-B','-c',program,command[-1]], env, cancel, emit)
        def receive(event):
            if event['stage'] == 'child':
                descendants.append(event['pid'])
                control.set()
        with patch.object(youtube, 'check_installation'), patch.object(youtube, 'run_stage', side_effect=stage):
            with self.assertRaises(Cancelled):
                with youtube.temporary_youtube_audio('https://youtu.be/BaW_jenozKc',settings=self.settings,
                        cancel=control,emit=receive):
                    self.fail('Cancelled downloader yielded audio')
        self.assertEqual(len(descendants), 1)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
        handle = kernel.OpenProcess(0x1000,False,descendants[0])
        if handle:
            try:
                code = ctypes.c_ulong()
                kernel.GetExitCodeProcess(handle,ctypes.byref(code))
                self.assertNotEqual(code.value,259, 'Downloader descendant is still active')
            finally:
                kernel.CloseHandle(handle)
        self.assert_no_media()
