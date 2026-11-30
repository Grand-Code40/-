"""Temporarily fetch audio only from one public YouTube item in an owned worker."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from pipeline import Cancelled, HOME, JobControl, RUNS, run_stage


RUNTIME = RUNS/'youtube-transcriber-2026-11-02'
URL_ERROR = 'Вставьте ссылку на одно видео с youtube.com или youtu.be.'
AUDIO_SUFFIXES = frozenset(('.m4a', '.webm', '.ogg', '.opus', '.aac', '.mp3', '.flac'))


@dataclass
class DownloadSettings:
    home: Path = HOME
    runtime: Path = RUNTIME
    python: Path = RUNS/'pii-comparison-2026-11-01/.venv/Scripts/python.exe'
    ffmpeg: Path = RUNS/'gigaam-2026-11-02/bin/ffmpeg.exe'

    @property
    def node(self):
        return self.runtime/'bin/node.exe'


def canonical_url(value):
    """Reconstruct a fixed YouTube URL; no supplied query/path reaches a command."""
    if not isinstance(value, str):
        raise ValueError(URL_ERROR)
    value = value.strip()
    if not value or len(value) > 2048 or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        raise ValueError(URL_ERROR)
    if '://' not in value:
        value = 'https://' + value
    try:
        parts = urlsplit(value)
        if parts.scheme not in ('http', 'https') or parts.username or parts.password or parts.port is not None:
            raise ValueError(URL_ERROR)
        host = parts.hostname
        if host in ('youtu.be', 'www.youtu.be'):
            video_id = parts.path.removeprefix('/')
        elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'):
            if parts.path == '/watch':
                ids = parse_qs(parts.query).get('v', [])
                video_id = ids[0] if len(ids) == 1 else ''
            else:
                match = re.fullmatch(r'/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?', parts.path)
                video_id = match[1] if match else ''
        else:
            raise ValueError(URL_ERROR)
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            raise ValueError(URL_ERROR)
    except (ValueError, UnicodeError):
        raise ValueError(URL_ERROR) from None
    return 'https://www.youtube.com/watch?v=' + video_id


def check_installation(settings):
    for path in (settings.python, settings.ffmpeg, settings.node,
                 settings.runtime/'deps/yt_dlp/__init__.py', settings.runtime/'deps/yt_dlp_ejs/__init__.py'):
        if not path.is_file():
            raise RuntimeError('Не установлен загрузчик YouTube. Запустите Setup.cmd для восстановления.')


@contextmanager
def temporary_youtube_audio(url, *, home=HOME, settings=None, cancel=None, emit=lambda event: None,
                            prefer_captions=False):
    """Yield owned compressed audio or, when requested, timed captions.

    The caller may unlink the yielded path as soon as ASR finishes, before PII
    processing. The control is deliberately not published by this downloader.
    """
    url = canonical_url(url)
    settings = settings or DownloadSettings(home=Path(home))
    home = settings.home.resolve()
    if home == RUNS.resolve() or not home.is_relative_to(RUNS.resolve()):
        raise ValueError('Рабочая папка должна находиться внутри D:\\DrawingAI_runs.')
    cancel = cancel or JobControl()
    if not isinstance(cancel, JobControl):
        raise TypeError('temporary_youtube_audio requires JobControl.')
    if cancel.is_set():
        raise Cancelled()
    check_installation(settings)
    (home/'temp').mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='youtube-', dir=home/'temp') as temporary:
        job = Path(temporary).resolve()
        request = job/'request.json'
        request.write_text(json.dumps({'url':url, 'runtime':str(settings.runtime),
            'ffmpeg':str(settings.ffmpeg), 'prefer_captions':prefer_captions}, ensure_ascii=False), encoding='utf-8')
        env = os.environ.copy()
        env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', TEMP=str(job), TMP=str(job),
                   XDG_CACHE_HOME=str(job/'cache'), DENO_DIR=str(job/'cache/deno'),
                   YTDLP_NO_PLUGINS='1')
        env.pop('PYTHONPATH', None)
        emit({'stage':'youtube_loading'})
        run_stage([str(settings.python), '-B', str(Path(__file__).resolve()), '--worker', str(request)],
                  env, cancel, emit)
        if cancel.is_set():
            raise Cancelled()
        candidates = list(job.glob('YouTube_' + url.rsplit('=', 1)[1] + '.*'))
        if len(candidates) != 1:
            raise RuntimeError('YouTube не вернул отдельную аудиодорожку. Попробуйте другую ссылку.')
        audio = candidates[0].resolve()
        allowed = AUDIO_SUFFIXES | {'.json'} if prefer_captions else AUDIO_SUFFIXES
        if (audio.parent != job or audio.suffix not in allowed or
                not audio.is_file() or audio.stat().st_size == 0):
            raise RuntimeError('YouTube не вернул отдельную аудиодорожку. Попробуйте другую ссылку.')
        if cancel.is_set():
            raise Cancelled()
        yield audio
        if cancel.is_set():
            raise Cancelled()


class _SilentLogger:
    """Never persist extractor messages, which can contain signed URLs or titles."""
    def debug(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


def downloader_options(job, settings, emit):
    def progress(data):
        if data.get('status') == 'finished':
            emit({'stage':'youtube_preparing'})
        elif data.get('status') == 'downloading':
            event = {'stage':'youtube_downloading'}
            for key, value in (('downloaded_bytes',data.get('downloaded_bytes')),
                               ('total_bytes',data.get('total_bytes') or data.get('total_bytes_estimate'))):
                if isinstance(value, (float,int)) and not isinstance(value,bool) and math.isfinite(value) and value >= 0:
                    event[key] = value
            emit(event)

    def public_video(info, *, incomplete=False):
        if info.get('is_live') or info.get('live_status') in ('is_live','is_upcoming','post_live'):
            return 'LIVE_VIDEO_UNSUPPORTED'
        if info.get('availability') not in (None,'public','unlisted'):
            return 'PUBLIC_VIDEO_REQUIRED'
        # yt-dlp calls this again with complete, selected-format metadata BEFORE
        # the actual download. No video or unknown codec can reach that stage.
        if not incomplete:
            formats = [info, *(info.get('requested_formats') or [])]
            if any(f.get('vcodec') != 'none' or not isinstance(f.get('acodec'), str)
                   or f['acodec'] in ('', 'none', 'unknown') for f in formats):
                return 'AUDIO_ONLY_REQUIRED'
        return None

    return {
        'noplaylist':True, 'allowed_extractors':['youtube'], 'ignoreerrors':False,
        'cachedir':False, 'cookiefile':None, 'cookiesfrombrowser':None, 'usenetrc':False,
        'remote_components':[], 'js_runtimes':{'node':{'path':str(settings.node)}},
        'paths':{'home':str(job), 'temp':str(job)},
        'outtmpl':{'default':str(job/'download.%(ext)s')},
        'format':'bestaudio[ext=m4a]/bestaudio', 'ffmpeg_location':str(settings.ffmpeg),
        'writeinfojson':False, 'writethumbnail':False, 'writesubtitles':False,
        'writeautomaticsub':False, 'keep_fragments':False,
        'overwrites':False, 'continuedl':False, 'retries':2, 'fragment_retries':2,
        'socket_timeout':20, 'concurrent_fragment_downloads':1,
        'quiet':True, 'no_warnings':True, 'noprogress':True, 'logger':_SilentLogger(),
        'progress_hooks':[progress], 'match_filter':public_video,
    }


def safe_download_error(detail):
    message = str(detail).lower()
    if 'audio_only_required' in message:
        return 'Для этой ссылки не найдена отдельная аудиодорожка. Попробуйте другое видео.'
    if 'live_video_unsupported' in message:
        return 'Прямой эфир ещё не завершён. Выберите опубликованное видео.'
    if any(word in message for word in ('public_video_required','private video','sign in','login','age-restricted','members-only')):
        return 'YouTube требует вход или ограничивает доступ. Выберите общедоступное видео без авторизации.'
    if any(word in message for word in ('unavailable','removed','not available','copyright','geo restricted')):
        return 'Видео недоступно для загрузки. Проверьте ссылку или выберите другое видео.'
    if any(word in message for word in ('no space','not enough space','winerror 112','disk full')):
        return 'На диске D: не хватает места. Освободите место и повторите загрузку.'
    if any(word in message for word in ('timed out','network','connection','urlopen','http error','certificate','resolve')):
        return 'Не удалось получить аудио с YouTube. Проверьте интернет и повторите загрузку.'
    if any(word in message for word in ('format','javascript','challenge','no module named')):
        return 'Не удалось получить аудио. Попробуйте другую ссылку или обновите программу.'
    return 'Не удалось получить аудио с YouTube. Проверьте доступность ссылки и повторите попытку.'


def caption_tracks(info):
    manual = info.get('subtitles') or {}
    automatic = info.get('automatic_captions') or {}
    language = (info.get('language') or '').lower()
    if not language:
        originals = {key.lower().split('-')[0] for key in automatic if key.endswith('-orig')}
        candidates = originals or {key.lower().split('-')[0] for key in manual if key != 'live_chat'}
        if len(candidates) == 1:
            language = candidates.pop()
    base = language.split('-')[0]
    if base not in ('en', 'ru'):
        return
    seen = set()
    for tracks in (manual, automatic):
        keys = [key for key in tracks if key.lower().split('-')[0] == base]
        keys.sort(key=lambda key: (key.lower().removesuffix('-orig') != language,
                                   not key.endswith('-orig'), key.lower() != base))
        for key in keys:
            for track in tracks[key]:
                url = track.get('url', '')
                if track.get('ext') != 'json3' or not url or url in seen or 'tlang' in parse_qs(urlsplit(url).query):
                    continue
                seen.add(url)
                yield base, url


def caption_segments(payload, duration):
    segments = []
    for cue in payload['events']:
        text = ' '.join(''.join(part.get('utf8','') for part in cue.get('segs', [])).split())
        if not text:
            continue
        start = cue['tStartMs'] / 1000
        end = min(duration, start + cue['dDurationMs'] / 1000)
        if not math.isfinite(start) or start < 0 or end <= start:
            continue
        if segments:
            previous = segments[-1]
            if previous['start'] == start and previous['text'] == text:
                continue
            if previous['start'] < start < previous['end']:
                previous['end'] = start
        segments.append({'start':start, 'end':end, 'text':text})
    return segments


def fetch_captions(downloader, info):
    started = time.perf_counter()
    duration = info.get('duration')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        return None
    for language, url in caption_tracks(info):
        # Listed tracks can be unavailable, throttled, empty or malformed.
        try:
            with downloader.urlopen(url) as response:
                segments = caption_segments(json.load(response), duration)
        except Exception:
            continue
        if segments:
            return dict(language=language, audio_seconds=duration, start_seconds=0,
                        timestamps_relative_to='original source', segments=segments,
                        model='YouTube captions', total_seconds=round(time.perf_counter()-started, 3),
                        vad_enabled=False)
    return None


def _download_in_worker(request, emit):
    job = request.parent.resolve()
    data = json.loads(request.read_text(encoding='utf-8'))
    url = canonical_url(data['url'])
    settings = DownloadSettings(runtime=Path(data['runtime']), ffmpeg=Path(data['ffmpeg']))
    sys.path.insert(0, str(settings.runtime/'deps'))
    from yt_dlp import YoutubeDL
    from yt_dlp.globals import plugin_dirs
    plugin_dirs.value = []
    options = downloader_options(job, settings, emit)
    completed = []
    options['post_hooks'] = [completed.append]
    with YoutubeDL(options) as downloader:
        if data.get('prefer_captions'):
            emit({'stage':'youtube_captions'})
            info = downloader.extract_info(url, download=False)
            if not info or info.get('_type') in ('playlist', 'multi_video'):
                raise RuntimeError('PUBLIC_VIDEO_REQUIRED')
            if rejection := options['match_filter'](info, incomplete=False):
                raise RuntimeError(rejection)
            captions = fetch_captions(downloader, info)
            if captions is not None:
                destination = job/('YouTube_' + url.rsplit('=', 1)[1] + '.json')
                destination.write_text(json.dumps(captions, ensure_ascii=False), encoding='utf-8')
                return
            emit({'stage':'youtube_fallback'})
        info = downloader.extract_info(url, download=True)
    if not info:
        raise RuntimeError('PUBLIC_VIDEO_REQUIRED')
    if rejection := options['match_filter'](info, incomplete=False):
        raise RuntimeError(rejection)
    if info.get('_type') in ('playlist', 'multi_video') or len(completed) != 1:
        raise RuntimeError('PUBLIC_VIDEO_REQUIRED')
    source = Path(completed[0]).resolve()
    if not source.is_relative_to(job) or not source.is_file():
        raise RuntimeError('Downloaded file missing')
    if source.suffix.lower() not in AUDIO_SUFFIXES:
        raise RuntimeError('AUDIO_ONLY_REQUIRED')
    emit({'stage':'youtube_preparing'})
    destination = job/('YouTube_' + url.rsplit('=', 1)[1] + source.suffix.lower())
    source.replace(destination)


if __name__ == '__main__':
    def emit(event):
        print('@@' + json.dumps(event, ensure_ascii=False), flush=True)
    try:
        if len(sys.argv) != 3 or sys.argv[1] != '--worker':
            raise ValueError('Worker request required')
        _download_in_worker(Path(sys.argv[2]), emit)
    except Exception as error:
        emit({'stage':'error', 'message':safe_download_error(error)})
        raise SystemExit(1) from None
