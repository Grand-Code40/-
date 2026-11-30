"""Memory-only transcript preview and explicitly approximate pipeline progress."""
import math
from datetime import datetime


STAGES = {'decoding':'Подготавливаю запись…', 'decoded':'Запись подготовлена',
          'asr_loading':'Подготавливаю распознавание…', 'transcribing':'Распознаю речь…',
          'privacy_loading':'Подготавливаю обезличивание…', 'diarizing':'Разделяю голоса…',
          'speech_filtering':'Отделяю речь от пауз…', 'aligning':'Собираю диалог по спикерам…',
          'language_detection':'Определяю язык речи…', 'language_en':'Язык речи — английский',
          'language_ru':'Язык речи — русский',
          'anonymizing':'Обезличиваю текст…', 'saving':'Сохраняю текст…', 'saved':'Сохраняю текст…'}
DOWNLOAD_STAGES = {'youtube_loading':'Подключаюсь к YouTube…',
                   'youtube_captions':'Проверяю готовые субтитры…',
                   'youtube_fallback':'Субтитры недоступны. Получаю аудио…',
                   'youtube_downloading':'Скачиваю аудио с YouTube…',
                   'youtube_preparing':'Подготавливаю аудио…'}


def safe_status_event(event):
    """Diagnostic files contain counters, never draft text or worker error content."""
    safe = {'stage':event.get('stage','unknown')}
    for key in ('current','total','seconds','audio_seconds','uploaded_bytes','total_bytes','replacements'):
        value = event.get(key)
        if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value):
            safe[key] = value
    for key in ('preview','remote_verified'):
        if isinstance(event.get(key),bool):
            safe[key] = event[key]
    # The completed output location is useful to CLI smoke checks; no text payloads.
    if event.get('stage') == 'complete' and isinstance(event.get('folder'),str):
        safe['folder'] = event['folder']
    return safe


class ProcessingProgress:
    def __init__(self, max_chars=250_000):
        self.max_chars = max_chars
        self.text_version = self.text_generation = 0
        self.reset()

    def _replace(self, text):
        self.truncated = len(text) > self.max_chars
        self.trimmed_chars = max(0,len(text)-self.max_chars)
        self.text = text[-self.max_chars:]
        self.text_version += 1
        self.text_generation += 1

    def reset(self):
        self.active = self.anonymized = False
        self.audio_progress = False
        self.speakers_pending = False
        self.stage, self.percent = 'idle', 0
        self.live_mode=False;self.live_caption='Слушаю встречу'
        self.source = ''
        self.download_percent = None
        self.history = []
        self.received_chars, self.audio_seconds = 0, 0.0
        self._line_chars = 0
        self._replace('')

    def _display_draft(self, text):
        # Tk word wrapping is quadratic for a single huge logical line. Add visual
        # paragraph breaks at whitespace; keep every word, and leave final TXT exact.
        output=[]
        for char in text:
            if char in '\r\n':
                self._line_chars=0
            elif char.isspace() and self._line_chars >= 700:
                char='\n'
                self._line_chars=0
            else:
                # A malformed token with no whitespace must not freeze the window.
                if self._line_chars >= 1000:
                    output.append('\n')
                    self._line_chars=0
                self._line_chars+=1
            output.append(char)
        return ''.join(output)

    def _set_stage(self, stage):
        changed = self.stage != stage
        self.stage = stage
        if changed:
            # Only our own captions go in the in-memory log, never worker payloads.
            self.history.append(f'{datetime.now():%H:%M:%S}  {self.caption}')
            self.history = self.history[-80:]

    def begin(self, *, speakers=False, source='', downloading=False):
        self.reset()
        self.active = True
        self.source = source
        self.speakers_pending = bool(speakers)
        self._set_stage('youtube_loading' if downloading else 'decoding')

    def update(self, event):
        if not self.active:
            return
        stage = event.get('stage')
        if stage=='live_health':
            self.live_mode=True
            code=event.get('health')
            self.live_caption={'warming':'Прогреваю локальные модели…','ready':'Слушаю · локальное обезличивание',
                'connected':'Агент подключён','paused':'Анализ на паузе · запись продолжается',
                'auth_required':'Требуется вход · запись продолжается','quota_exceeded':'Квота подписки недоступна · запись продолжается','gap':'Есть пропуск живого анализа',
                'retry_wait':'Ожидаю повтор анализа · запись продолжается','budget_wait':'Ожидаю бюджет анализа',
                'failed':'Помощник недоступен · запись продолжается','worker_failed':'Локальная модель остановилась',
                'asr_loading':'Прогреваю распознавание…','privacy_loading':'Прогреваю обезличивание…',
                'runtime_loading':'Подготавливаю локальную обработку…','capture_ready':'Живой звук подключён',
                'disk_error':'Не удалось сохранить безопасный текст','invalid_reply':'Анализ приостановлен: ответ отклонён'}.get(code,self.live_caption)
            return
        if stage in DOWNLOAD_STAGES:
            if stage == 'youtube_downloading':
                total, current = event.get('total_bytes',0), event.get('downloaded_bytes',0)
                if isinstance(total,(int,float)) and isinstance(current,(int,float)) and total > 0 and math.isfinite(current/total):
                    self.download_percent = min(100,max(0,100*current/total))
                    self.percent = max(self.percent,self.download_percent*.08)
            elif stage == 'youtube_preparing':
                self.percent = max(self.percent,9)
            self._set_stage(stage)
            return
        if stage == 'text_preview':
            if event.get('anonymized') is True:
                self.anonymized = True
            elif event.get('anonymized') is False:
                self.anonymized = False
            if event.get('speakers_ready') is True:
                self.speakers_pending = False
            text = event.get('text','')
            if not isinstance(text,str):
                return
            if event.get('replace'):
                self.received_chars = len(text)
                self._line_chars=0
                self._replace(self._display_draft(text))
            else:
                self.received_chars += len(text)
                combined = self.text + self._display_draft(text)
                removed = max(0,len(combined)-self.max_chars)
                self.trimmed_chars += removed
                self.truncated = self.truncated or removed > 0
                self.text = combined[removed:]
                self.text_version += 1
            # Legacy workers without audio positions use a bounded estimate.
            if not self.audio_progress and self.audio_seconds > 0 and self.received_chars:
                fraction = min(.95, self.received_chars / (12 * self.audio_seconds))
                self.percent = max(self.percent,20 + 55 * fraction)
            return
        if stage not in STAGES:
            return
        self._set_stage(stage)
        target = {'decoding':0,'decoded':10,'diarizing':12,'asr_loading':18,
                  'speech_filtering':11,'language_detection':12,'language_en':13,'language_ru':13,'aligning':76,
                  'transcribing':20,'privacy_loading':78,'anonymizing':80,
                  'saving':99,'saved':99}[stage]
        if stage == 'decoded':
            seconds = event.get('audio_seconds',0)
            if isinstance(seconds,(int,float)) and math.isfinite(seconds):
                self.audio_seconds = max(0,seconds)
        if stage == 'transcribing':
            fraction = event.get('progress')
            if isinstance(fraction, (int,float)) and math.isfinite(fraction):
                if event.get('estimated') is False:
                    self.audio_progress = True
                    target = 20 + 55 * min(1,max(0,fraction))
                elif fraction == 1.0:
                    target = 75
        if stage == 'anonymizing':
            current, total = event.get('current',0), event.get('total',0)
            if isinstance(current,(int,float)) and isinstance(total,(int,float)) and total > 0:
                fraction = min(1,max(0,current/total))
                target += 18 * fraction
        self.percent = min(99,max(self.percent,target))

    def finish(self, text):
        self._replace(text)
        self.active, self.anonymized = False, True
        self.speakers_pending = False
        self.percent = 100
        self._set_stage('complete')

    def abort(self, stage='cancelled'):
        self._replace('')
        self.received_chars = 0
        self.active = self.anonymized = False
        self.speakers_pending = False
        self._set_stage(stage)
        self.percent = min(99,self.percent)

    @property
    def caption(self):
        if self.live_mode:return self.live_caption
        if self.stage in DOWNLOAD_STAGES:
            if self.stage == 'youtube_downloading' and self.download_percent is not None:
                return f'Скачиваю аудио с YouTube · {self.download_percent:.0f}%'
            return DOWNLOAD_STAGES[self.stage]
        if self.stage in STAGES:
            return STAGES[self.stage]
        return {'idle':'Ожидаю начала обработки',
            'complete':'Готово. Текст сохранён.', 'stopping':'Останавливаю обработку…',
            'cancelled':'Обработка остановлена', 'failed':'Не удалось завершить обработку'}[self.stage]

    @property
    def percent_label(self):
        if self.live_mode:return 'В эфире'
        if self.stage == 'idle':
            return '—'
        return '100%' if self.stage == 'complete' else f'≈ {int(self.percent)}%'
