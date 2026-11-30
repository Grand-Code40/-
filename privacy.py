"""Offline Metrika detection and timestamp-preserving text replacement."""
from collections import Counter
import re
import time

LABELS = ['ru_pii_person', 'ru_pii_location', 'ru_pii_date',
          'ru_pii_phone', 'ru_pii_email', 'ru_pii']
KINDS = dict(zip(LABELS, ['PERSON', 'ADDRESS', 'DATE', 'PHONE', 'EMAIL', 'PII']))
TAGS = {'PERSON': 'ИМЯ', 'ADDRESS': 'АДРЕС', 'DATE': 'ДАТА',
        'PHONE': 'ТЕЛЕФОН', 'EMAIL': 'ПОЧТА', 'PII': 'ДАННЫЕ'}
ENGLISH_KINDS = {
    **dict.fromkeys('person full_name first_name middle_name last_name'.split(), 'PERSON'),
    **dict.fromkeys('address street_address city state_or_region postal_code country'.split(), 'ADDRESS'),
    **dict.fromkeys('date_of_birth sensitive_date document_date expiration_date transaction_date'.split(), 'DATE'),
    'email':'EMAIL', 'phone_number':'PHONE',
    **dict.fromkeys(('government_id national_id_number passport_number drivers_license_number license_number '
                     'tax_id tax_number bank_account account_number routing_number iban payment_card card_number '
                     'card_expiry card_cvv username ip_address account_id sensitive_account_id password secret '
                     'api_key access_token recovery_code').split(), 'PII'),
}
# Standalone name and place fragments can be ordinary words in spoken English.
ENGLISH_THRESHOLDS = dict.fromkeys(
    'person first_name middle_name last_name city state_or_region country'.split(), 0.9)


def token_windows(text, offsets, core=512, context=96):
    if core < 1 or context < 0:
        raise ValueError('Invalid text window settings')
    offsets = [(int(a), int(b)) for a, b in offsets if b > a]
    if not offsets:
        if text:
            yield 0, len(text)
        return
    for index in range(0, len(offsets), core):
        first, last = max(0, index-context), min(len(offsets), index+core+context)
        start = offsets[first][0] if first else 0
        end = offsets[last-1][1] if last < len(offsets) else len(text)
        if not 0 <= start < end <= len(text):
            raise ValueError('Tokenizer returned invalid text offsets')
        yield start, end


def merge_spans(text, spans):
    merged = []
    for raw in sorted(spans, key=lambda s: (s['start'], s['end'])):
        span = {'start': int(raw['start']), 'end': int(raw['end']),
                'label': KINDS.get(raw['label'], raw['label'])}
        if not 0 <= span['start'] < span['end'] <= len(text):
            raise ValueError('Модель вернула неверные границы замены.')
        if span['label'] not in TAGS:
            raise ValueError('Неизвестный тип персональных данных.')
        if merged:
            prior = merged[-1]
            gap = text[prior['end']:span['start']]
            if span['start'] < prior['end'] or (span['label'] == prior['label'] and (not gap or gap.isspace())):
                prior['end'] = max(prior['end'], span['end'])
                if prior['label'] == 'PII':
                    prior['label'] = span['label']
                elif span['label'] != 'PII' and span['label'] != prior['label']:
                    prior['label'] = 'PII'
                continue
        merged.append(span)
    return merged


class ReplacementMap:
    """Session-owned identity map. Never serialized or logged."""
    def __init__(self):
        self.mapping, self.counts = {}, Counter()

    def clear(self):
        self.mapping.clear(); self.counts.clear()


def mask_segments(segments, spans, *, replacements=None):
    text = '\n'.join(segment['text'] for segment in segments)
    spans = merge_spans(text, spans)
    owner = replacements if replacements is not None else ReplacementMap()
    mapping, counts = owner.mapping, owner.counts
    for span in spans:
        identity=' '.join(text[span['start']:span['end']].casefold().split())
        if span['label']=='PHONE':identity=re.sub(r'\D','',identity)
        elif span['label']=='EMAIL':identity=re.sub(r'\s','',identity)
        key = (span['label'], identity)
        if key not in mapping:
            counts[span['label']] += 1
            mapping[key] = f'[{TAGS[span["label"]]}_{counts[span["label"]]}]'
        span['replacement'] = mapping[key]
    output, cursor = [], 0
    for segment in segments:
        first, last = cursor, cursor + len(segment['text'])
        pieces, local_cursor = [], 0
        for span in spans:
            if span['end'] <= first:
                continue
            if span['start'] >= last:
                break
            a, b = max(first, span['start'])-first, min(last, span['end'])-first
            pieces.extend([segment['text'][local_cursor:a], span['replacement']])
            local_cursor = b
        pieces.append(segment['text'][local_cursor:])
        # Keep only public fields, never unknown source metadata.
        public = {'start': segment['start'], 'end': segment['end'], 'text': ''.join(pieces)}
        if 'speaker' in segment:
            from diarization import safe_speaker
            public['speaker'] = safe_speaker(segment['speaker'])
        output.append(public)
        cursor = last + 1
    return output, len(spans)


class Metrika:
    def __init__(self, model_dir, emit=lambda **event: None, *, cpu_threads=8, language='ru'):
        self.emit = emit
        self.kinds = ENGLISH_KINDS if language == 'en' else KINDS
        emit(stage='privacy_loading')
        started = time.perf_counter()
        import torch
        torch.set_num_threads(cpu_threads)
        torch.set_num_interop_threads(1)
        from gliner2 import AutoExtractor
        from transformers.initialization import no_init_weights
        self.torch = torch
        # All parameters/buffers and outputs were compared with the standard loader.
        # The checkpoint replaces random initialization; skip that startup work.
        with no_init_weights():
            self.model = AutoExtractor.from_pretrained(str(model_dir)).to('cpu').eval()
        self.tokenizer = self.model.processor.tokenizer
        self.load_seconds = time.perf_counter()-started

    def anonymize(self, segments, *, replacements=None):
        text = '\n'.join(s['text'] for s in segments)
        if not text.strip():
            return mask_segments(segments, [], replacements=replacements)
        offsets = self.tokenizer(text, return_offsets_mapping=True, add_special_tokens=False,
                                 truncation=False)['offset_mapping']
        windows = list(token_windows(text, offsets))
        spans = []
        thresholds = ENGLISH_THRESHOLDS if self.kinds is ENGLISH_KINDS else {}
        protected=[m.span() for m in re.finditer(r'\[(?:ИМЯ|АДРЕС|ДАТА|ТЕЛЕФОН|ПОЧТА|ДАННЫЕ)_\d+\]',text)]
        for index, (start, end) in enumerate(windows):
            self.emit(stage='anonymizing', current=index, total=len(windows))
            with self.torch.inference_mode():
                result = self.model.extract_entities(text[start:end], list(self.kinds), threshold=0.5,
                                                     include_spans=True, include_confidence=bool(thresholds))
            for label, found in result['entities'].items():
                for item in found:
                    if label in thresholds and item['confidence'] < thresholds[label]:
                        continue
                    if not 0 <= item['start'] < item['end'] <= end-start:
                        raise ValueError('Неверные границы найденного фрагмента.')
                    a,b=start+item['start'],start+item['end']
                    if not any(a<right and b>left for left,right in protected):
                        spans.append({'start': a, 'end': b, 'label': self.kinds[label]})
        self.emit(stage='anonymizing', current=len(windows), total=len(windows))
        return mask_segments(segments, spans, replacements=replacements)
