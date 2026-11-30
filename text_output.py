"""Readable paragraphs from anonymized speech, with no additional model."""
import re
from itertools import groupby

from diarization import safe_speaker

SENTENCE_END = re.compile(r'[.!?…][»"\)\]]*$')
SENTENCE_BREAK = re.compile(r'[.!?…][»"\)\]]*(?=\s)')


def speaker_prefix(segment):
    if 'speaker' not in segment:
        return ''
    speaker = safe_speaker(segment['speaker'])
    return f'Спикер {speaker if speaker is not None else "?"}: '


def segment_text(segment):
    return speaker_prefix(segment) + segment['text']


def paragraph_text(segments):
    paragraphs = []
    # Speaker changes always start a paragraph, even for a one-word reply.
    for _, turn in groupby(segments, key=speaker_prefix):
        turn = list(turn)
        prefix = speaker_prefix(turn[0])
        paragraphs.extend(prefix + text for text in _paragraphs(turn))
    return '\n\n'.join(paragraphs)+'\n' if paragraphs else 'Речь не обнаружена.\n'


def _paragraphs(segments):
    paragraphs=[]
    pending=''
    previous_end=None
    for segment in segments:
        text=' '.join(segment['text'].split())
        if not text:
            continue
        gap=0.0 if previous_end is None else segment['start']-previous_end
        if len(pending)>=140 and gap>=1.6 and (SENTENCE_END.search(pending) or gap>=2.5):
            paragraphs.append(pending)
            pending=''
        pending=(pending+' '+text).strip()
        # Prefer complete sentences. For speech without punctuation, break
        # only at a space; never cut a word or a replacement such as [ИМЯ_1].
        while len(pending)>650:
            endings=[match.end() for match in SENTENCE_BREAK.finditer(pending,0,651)
                     if match.end()>=140]
            cut=endings[-1] if endings else pending.rfind(' ',0,651)
            if cut<=0:
                cut=pending.find(' ',650)
            if cut<0:
                break
            paragraphs.append(pending[:cut].strip())
            pending=pending[cut:].strip()
        if len(pending)>=450 and SENTENCE_END.search(pending):
            paragraphs.append(pending)
            pending=''
        previous_end=segment['end']
    if pending:
        paragraphs.append(pending)
    return paragraphs
