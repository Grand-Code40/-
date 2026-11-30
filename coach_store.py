"""Only filtered segments and validated snapshots, atomically finalized on D:."""
from datetime import datetime
import json
from pathlib import Path
import re
import uuid
from coach_types import SafeSegment, ITEMS, STATUSES
from preferences import atomic_json


class CoachStore:
    def __init__(self,root,session_id):
        if not re.fullmatch('[a-zA-Z0-9-]{1,80}',session_id):raise ValueError('Неверная сессия.')
        self.root=Path(root);self.folder=self.root/'coaching/sessions'/session_id
        self.folder.mkdir(parents=True,exist_ok=True)
        atomic_json(self.folder/'status.json',dict(status='partial',session_id=session_id))
        self.session_id=session_id
        self.result=None

    def append_safe(self,segment):
        from dataclasses import asdict
        if type(segment) is not SafeSegment or segment.session_id!=self.session_id:
            raise TypeError('В журнале допустимы только безопасные реплики.')
        with (self.folder/'segments.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(asdict(segment),ensure_ascii=False)+'\n')

    def save_snapshot(self,snapshot):atomic_json(self.folder/'snapshot.json',snapshot)

    def finish(self,snapshot,status,usage=None):
        if self.result and self.result.is_file():return self.result
        self.save_snapshot(snapshot)
        lines=['Помощник встречи', 'Полнота: '+('полная' if status=='complete' else 'неполная'),'',snapshot.get('stage',''),snapshot.get('summary',''),
            'Понимание агента: '+snapshot.get('interpretation','')]
        for value in snapshot['problems'].values():
            lines+=['',value['title']]
            points=value.get('checkpoints',{})
            if not points and snapshot.get('checklist_version',1)<2:points=value['items']
            if not points:lines.append('Список ещё не составлен.')
            for key,item in points.items():
                title=item.get('title') or ITEMS.get(key,key)
                lines.append(f'{title} — {STATUSES[item["status"]]}'+(' · в истории' if item.get('retired') else '')+(' · '+item['reason'] if item['reason'] else ''))
                for e in item['evidence']:lines.append(f'  [{e["start_ms"]/1000:.1f} с; {", ".join(e["segment_ids"])}] «{e["quote"]}»')
        if snapshot.get('updates'):
            lines+=['','Как менялось понимание:']+[v['text'] for v in snapshot['updates']]
        if snapshot.get('owner_notes'):lines+=['','Дополнения владельца:']+snapshot['owner_notes']
        questions=[q['question'] for q in snapshot.get('questions',[]) if q['id'] not in snapshot.get('answered_question_ids',[])]
        if questions:lines+=['','Осталось уточнить:']+questions
        texts=self.root/'Транскрипции';texts.mkdir(parents=True,exist_ok=True)
        result=texts/(datetime.now().strftime('%Y-%m-%d_%H-%M-%S')+'_'+self.session_id[:8]+'_'+uuid.uuid4().hex[:6]+'_помощник.txt')
        temporary=result.with_suffix('.tmp')
        try:
            temporary.write_text('\n'.join(lines),encoding='utf-8');temporary.replace(result)
            atomic_json(self.folder/'status.json',dict(status=status,session_id=self.session_id,usage=usage or {}))
        except OSError:
            # Only these newly generated paths belong to this publication attempt.
            result.unlink(missing_ok=True);temporary.unlink(missing_ok=True)
            raise
        self.result=result
        return result
