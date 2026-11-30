"""Conservative neighboring-fragment filtering; raw text remains memory-only."""
import re
from coach_types import SafeSegment
from privacy import ReplacementMap, mask_segments

PHONE=re.compile(r'(?<!\w)(?:\+?\d[\d\s()\-]{6,}\d)(?!\w)')
EMAIL=re.compile(r'[\w.+-]+\s*@\s*[\w.-]+\s*\.\s*[a-zа-я]{2,}',re.I)
PHONE_TAIL=re.compile(r'(?:телефон\w*\s*[:—-]?\s*\+?|\+)([\d\s()\-]+)$',re.I)
EMAIL_TAIL=re.compile(r'[\w.+-]+\s*@\s*[\w.-]*$',re.I)
PARTIAL_PHONE=re.compile(r'(?:телефон\w*\s*[:—-]?\s*\+?|\+)(\d[\d\s()\-]*)',re.I)
PARTIAL_EMAIL=re.compile(r'[\w.+-]+\s*@\s*[\w.-]*',re.I)


def unfinished_identifier(text):
    phone=PHONE_TAIL.search(text);email=EMAIL_TAIL.search(text)
    return bool((phone and len(re.sub(r'\D','',phone.group(1)))<10)
                or (email and not EMAIL.fullmatch(email.group(0))))


class StreamingPrivacy:
    def __init__(self,session_id,metrika):
        self.session_id,self.metrika=session_id,metrika
        self.pending={};self.replacements=ReplacementMap()

    def _filter(self,segments):
        text='\n'.join(s['text'] for s in segments)
        spans=[]
        for pattern,label in ((PHONE,'PHONE'),(EMAIL,'EMAIL')):
            spans.extend(dict(start=m.start(),end=m.end(),label=label) for m in pattern.finditer(text))
        # Even an abandoned or final incomplete identifier must never be released
        # verbatim merely because it is too short for the full-number pattern.
        spans.extend(dict(start=m.start(1),end=m.end(1),label='PHONE') for m in PARTIAL_PHONE.finditer(text))
        spans.extend(dict(start=m.start(),end=m.end(),label='EMAIL') for m in PARTIAL_EMAIL.finditer(text))
        protected=[m.span() for m in re.finditer(r'\[(?:ИМЯ|АДРЕС|ДАТА|ТЕЛЕФОН|ПОЧТА|ДАННЫЕ)_\d+\]',text)]
        spans=[s for s in spans if not any(s['start']<right and s['end']>left for left,right in protected)]
        # Regex is a supplemental guard, never a substitute for Metrika.
        guarded,_=mask_segments(segments,spans,replacements=self.replacements)
        safe,count=self.metrika.anonymize(guarded,replacements=self.replacements)
        if len(safe)!=len(segments) or any(not isinstance(s.get('text'),str) for s in safe):
            raise RuntimeError('Фильтр вернул неполный результат. Отправка заблокирована.')
        return safe

    def _safe(self,original,text):
        return SafeSegment(original.session_id,original.segment_id,original.source,
                           original.start_ms,original.end_ms,text,1)

    def push(self,segment):
        if segment.session_id!=self.session_id or len(segment.text)>12000:
            raise ValueError('Некорректный фрагмент фильтра.')
        pending=self.pending.setdefault(segment.source,[])
        pending.append(segment)
        if len(pending)==1:return []
        combined='\n'.join(s.text for s in pending)
        if len(combined)>12000:raise RuntimeError('Незавершённая граница переполнена. Отправка заблокирована.')
        if unfinished_identifier(combined):return []
        values=self._filter([dict(start=s.start_ms,end=s.end_ms,text=s.text) for s in pending])
        # Store the already guarded current boundary, so the second half of a
        # split identifier cannot reappear when this tail is filtered again.
        from dataclasses import replace
        self.pending[segment.source]=[replace(segment,text=values[-1]['text'])]
        return [self._safe(original,value['text']) for original,value in zip(pending[:-1],values[:-1])]

    def flush(self,final=False):
        result=[]
        for source,segments in list(self.pending.items()):
            if not final and unfinished_identifier('\n'.join(s.text for s in segments)):continue
            values=self._filter([dict(start=s.start_ms,end=s.end_ms,text=s.text) for s in segments])
            result.extend(self._safe(segment,value['text']) for segment,value in zip(segments,values))
            self.pending.pop(source)
        return result

    def sanitize_text(self,text):
        if len(text)>30000:raise ValueError('Текст слишком длинный для одного безопасного блока.')
        return self._filter([dict(start=0,end=0,text=text)])[0]['text']

    def close(self):
        self.pending.clear();self.replacements.clear()
