"""Local authority: apply a whole reply only after validating every evidence link."""
from copy import deepcopy
import re
from coach_types import ITEMS, STATUSES, SafeSegment


def problem(title='Проблема'):
    return dict(title=title, items={key:dict(status='unknown', reason='', evidence=[], manual=False)
                                  for key in ITEMS}, facts=[],checkpoints={})


class CoachState:
    def __init__(self, session_id):
        self.session_id = session_id
        self.generation, self.revision = 1, 0
        self.segments, self.requests, self.applied = {}, {}, set()
        self.data = dict(session_id=session_id, current_problem_id='p1', problems={'p1':problem()},
                         summary='', hints=[], goals='',stage='',interpretation='',updates=[],questions=[],
                         owner_notes=[],answered_question_ids=[],checklist_version=2)

    def add_segments(self, segments):
        for segment in segments:
            if type(segment) is not SafeSegment or segment.session_id != self.session_id:
                raise TypeError('Требуются безопасные реплики текущей встречи.')
            self.segments[segment.segment_id] = segment

    def register(self, key, ids, rules):
        self.requests[key.request_id] = (key, set(ids), set(rules))

    def snapshot(self):
        return deepcopy({**self.data, 'revision':self.revision, 'generation':self.generation})

    def apply(self, key, reply):
        try:
            registered, allowed, rules = self.requests[key.request_id]
            if (registered != key or key.session_id != self.session_id or key.generation != self.generation
                    or key.base_revision != self.revision or key.request_id in self.applied):
                return False
            if not isinstance(reply, dict) or set(reply) - {'current_problem_id','problem_title','facts',
                    'checklist_changes','hint','summary','stage','interpretation','update','checkpoints','questions'}:
                return False
            pid = reply['current_problem_id']
            if not isinstance(pid,str) or not 1 <= len(pid) <= 40:
                return False
            draft = deepcopy(self.data)
            if pid not in draft['problems']:
                if len(draft['problems']) >= 30:
                    return False
                draft['problems'][pid] = problem()
            title = reply.get('problem_title','')
            if not isinstance(title,str) or len(title)>120:
                return False
            if title:
                draft['problems'][pid]['title'] = title
            points=reply.get('checkpoints',[])
            if not isinstance(points,list) or len(points)>3:return False
            for point in points:
                ident=point['id'];label=point['title'];status=point['status'];action=point['action']
                if (not re.fullmatch('[a-z0-9][a-z0-9-]{0,39}',ident) or not isinstance(label,str) or not 1<=len(label)<=70
                        or status not in ('unknown','partial','evidence') or action not in ('upsert','retire')
                        or point['rule_id'] not in rules or not isinstance(point['reason'],str) or len(point['reason'])>100):return False
                target_pid=point.get('problem_id',pid)
                if target_pid not in draft['problems']:return False
                target=draft['problems'][target_pid]['checkpoints'];old=target.get(ident)
                if old and old.get('manual'):continue
                ids,quote=point['segment_ids'],point['quote']
                if not isinstance(ids,list) or len(ids)>1 or not isinstance(quote,str) or len(quote)>180:return False
                if quote or ids:
                    if not ids or not quote.strip() or not set(ids)<=allowed or quote not in self.segments[ids[0]].text:return False
                elif action!='retire' and status!='unknown':return False
                if action=='retire':
                    if not old or not point['reason'].strip():return False
                    old.update(retired=True,retired_reason=point['reason']);continue
                if status=='evidence' and self.segments[ids[0]].text.rstrip().endswith('?'):return False
                if not old:
                    if len(target)>=40:return False
                    old=target[ident]=dict(title=label,status='unknown',reason='',evidence=[],manual=False,retired=False)
                old.update(title=label,status=status,reason=point['reason'],rule_id=point['rule_id'],retired=False)
                if quote:
                    evidence=dict(segment_ids=ids,quote=quote,start_ms=self.segments[ids[0]].start_ms,source=self.segments[ids[0]].source)
                    if evidence not in old['evidence']:old['evidence']=(old['evidence']+[evidence])[-8:]
                    if status=='evidence' and evidence not in draft['problems'][target_pid]['facts']:
                        draft['problems'][target_pid]['facts']=(draft['problems'][target_pid]['facts']+[evidence])[-40:]
            for group in ('facts','checklist_changes'):
                changes = reply.get(group, [])
                if not isinstance(changes,list) or len(changes)>16:
                    return False
                for item in changes:
                    target = item['problem_id']
                    if target not in draft['problems'] or item['item_id'] not in ITEMS:
                        return False
                    ids, quote = item['segment_ids'], item['quote']
                    status, reason = item.get('status','partial'), item.get('reason','')
                    if (not isinstance(ids,list) or not ids or len(ids)>8 or not set(ids)<=allowed
                            or not isinstance(quote,str) or not quote.strip() or len(quote)>800
                            or not any(quote in self.segments[i].text for i in ids)
                            or status not in STATUSES or not isinstance(reason,str) or len(reason)>300
                            or (status=='na' and not reason.strip())):
                        return False
                    # A quoted question is never evidence of an answer.
                    if status=='evidence' and all(self.segments[i].text.rstrip().endswith('?') for i in ids):
                        return False
                    entry = draft['problems'][target]['items'][item['item_id']]
                    if entry['manual']:
                        continue  # User corrections remain authoritative until explicitly cleared.
                    evidence = dict(segment_ids=ids,quote=quote,
                                    start_ms=min(self.segments[i].start_ms for i in ids))
                    if evidence not in entry['evidence']:
                        entry['evidence'] = (entry['evidence']+[evidence])[-8:]
                    entry.update(status=status,reason=reason)
                    if group=='facts' or status=='evidence':
                        draft['problems'][target]['facts'] = (draft['problems'][target]['facts']+[evidence])[-40:]
            hint = reply.get('hint')
            if hint is not None:
                if (not isinstance(hint,dict) or hint.get('problem_id')!=pid or hint.get('rule_id') not in rules
                        or not isinstance(hint.get('question'),str) or not 1<=len(hint['question'])<=350
                        or not isinstance(hint.get('reason',''),str) or len(hint.get('reason',''))>250):
                    return False
                draft['hints'] = (draft['hints']+[hint])[-30:]
            summary = reply.get('summary','')
            if not isinstance(summary,str) or len(summary)>1600:
                return False
            for name,limit in [('stage',80),('interpretation',240),('update',220)]:
                value=reply.get(name,'')
                if not isinstance(value,str) or len(value)>limit:return False
                if name!='update':draft[name]=value
            if 'questions' in reply:
                questions=reply['questions']
                if not isinstance(questions,list) or len(questions)>2:return False
                seen=set()
                for question in questions:
                    if (not re.fullmatch('[a-z0-9][a-z0-9-]{0,39}',question['id']) or question['id'] in seen
                            or not isinstance(question['question'],str) or not 1<=len(question['question'])<=200):return False
                    seen.add(question['id'])
                draft['questions']=[q for q in questions if q['id'] not in draft['answered_question_ids']]
            update=reply.get('update','').strip()
            if update and (not draft['updates'] or update.casefold()!=draft['updates'][-1]['text'].casefold()):
                draft['updates']=(draft['updates']+[dict(text=update,stage=draft['stage'],end_ms=max(self.segments[i].end_ms for i in allowed))])[-24:]
            draft.update(current_problem_id=pid,summary=summary)
            self.data = draft
            self.applied.add(key.request_id)
            self.revision += 1
            self.requests.pop(key.request_id,None)
            return True
        except (KeyError,TypeError,ValueError,AttributeError):
            return False

    def correct(self, problem_id, item_id, status, reason):
        points=self.data['problems'].get(problem_id,{}).get('checkpoints',{})
        if (item_id not in ITEMS and item_id not in points) or status not in STATUSES or (status=='na' and not reason.strip()):
            raise ValueError('Укажите допустимый статус и основание.')
        target=points if item_id in points else self.data['problems'].setdefault(problem_id,problem())['items']
        target[item_id].update(
            status=status,reason=reason[:300],manual=True)
        self.revision += 1

    def forget_consumed(self, pending_ids):
        self.segments = {key:s for key,s in self.segments.items() if key in pending_ids}
        self.requests.clear()
