"""Explicit raw/safe boundary and small immutable live-session contracts."""
from dataclasses import dataclass, field
import json

ITEMS = dict(context='Контекст работы', case='Недавний случай', frequency='Частота',
             cost='Последствия и затраты', workaround='Текущий обход', tried='Что пробовали',
             importance='Значимость и ограничения', next='Следующий шаг')
STATUSES = dict(unknown='Не выяснено', partial='Частично', evidence='Есть подтверждение', na='Не применимо')


@dataclass(frozen=True)
class RawSegment:
    session_id: str
    segment_id: str
    source: str
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class SafeSegment:
    session_id: str
    segment_id: str
    source: str
    start_ms: int
    end_ms: int
    text: str
    privacy_revision: int


@dataclass(frozen=True)
class RequestKey:
    session_id: str
    request_id: str
    generation: int
    base_revision: int


@dataclass
class CoachConfig:
    enabled: bool = False
    model_id: str = 'gpt-5.6-luna'
    profile_id: str = 'mom-test'
    profile_version: int = 1
    safe_preparation: str = ''
    context_chars: int = 8000
    reply_chars: int = 2400
    summary_chars: int = 1600
    session_tokens: int = 150000
    timeout_s: float = 35


@dataclass(frozen=True)
class SafeRequest:
    key: RequestKey
    purpose: str
    text: str
    segment_ids: tuple
    rule_ids: tuple = ()

    @property
    def context_chars(self):
        return len(self.text)+len(compact(reply_schema(self.purpose,self.rule_ids)))+220


@dataclass(frozen=True)
class BackendCapabilities:
    transport: str
    model_id: str
    usage_available: bool = True
    cancellation_supported: bool = True
    limitations: tuple = ()


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def reply_schema(purpose='coach',rule_ids=()):
    """The model and validator share one explicit evidence shape."""
    def obj(properties):
        return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)
    string=dict(type='string')
    if purpose=='prepare':
        sentence=dict(type='string',minLength=8,maxLength=300)
        return obj(dict(role={**sentence,'description':'Содержательная роль интервьюера на русском для этой темы.'},
            goal={**sentence,'description':'Конкретная цель интервью на русском по контексту пользователя.'},
            priorities=dict(type='array',items=sentence,minItems=1,maxItems=3)))
    if purpose=='rules':
        card=obj(dict(id=string,instruction=string,applicability=string,example=string,
            page_start=dict(type='integer',minimum=1),page_end=dict(type='integer',minimum=1)))
        return obj(dict(rules=dict(type='array',items=card,minItems=1,maxItems=8)))
    identity=dict(type='string',pattern='^[a-z0-9][a-z0-9-]{0,39}$')
    rule=dict(type='string',enum=list(rule_ids)) if rule_ids else string
    point=obj(dict(problem_id=string,id=identity,title=dict(type='string',minLength=1,maxLength=70),
        status=dict(type='string',enum=['unknown','partial','evidence']),action=dict(type='string',enum=['upsert','retire']),
        segment_ids=dict(type='array',items=string,maxItems=1),quote=dict(type='string',maxLength=100),
        reason=dict(type='string',maxLength=100),rule_id=rule))
    hint=obj(dict(problem_id=string,rule_id=rule,question=dict(type='string',maxLength=180),reason=dict(type='string',maxLength=100)))
    question=obj(dict(id=identity,question=dict(type='string',minLength=1,maxLength=200)))
    return obj(dict(current_problem_id=string,problem_title=dict(type='string',maxLength=100),
        stage=dict(type='string',maxLength=80),summary=dict(type='string',maxLength=360),
        update=dict(type='string',maxLength=200),interpretation=dict(type='string',maxLength=240),
        checkpoints=dict(type='array',items=point,maxItems=3),questions=dict(type='array',items=question,maxItems=2),
        hint=dict(anyOf=[dict(type='null'),hint]) if rule_ids else dict(type='null')))
