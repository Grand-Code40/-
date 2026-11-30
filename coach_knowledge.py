"""Local, versioned PDF/TXT library and lexical retrieval of reviewed rule cards."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import uuid
from preferences import atomic_json


class KnowledgeStore:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.builtin=json.loads((Path(__file__).parent/'assets/coaching/mom_test.ru.json').read_text(encoding='utf-8'))

    def profile(self,profile_id='mom-test',version=1):
        if profile_id=='mom-test' and version==1:return deepcopy(self.builtin)
        if not re.fullmatch(r'[a-zA-Z0-9-]{1,64}',profile_id):raise ValueError('Неверный профиль.')
        return json.loads((self.root/'profiles'/f'{profile_id}-{int(version)}.json').read_text(encoding='utf-8'))

    def profiles(self):
        values=[dict(id='mom-test',version=1,title=self.builtin['title'])]
        for path in (self.root/'profiles').glob('*.json'):
            try:
                data=json.loads(path.read_text(encoding='utf-8'));values.append({k:data[k] for k in ('id','version','title')})
            except (OSError,ValueError,KeyError):pass
        return values

    def import_document(self,path):
        path=Path(path)
        if path.stat().st_size>50*1024*1024:raise ValueError('Для первой версии выберите файл до 50 МБ.')
        identity=hashlib.sha256(path.read_bytes()).hexdigest()[:24]
        folder=self.root/'documents'/identity
        if (folder/'document.json').is_file() and (folder/'pages.json').is_file():
            return json.loads((folder/'document.json').read_text(encoding='utf-8'))
        if path.suffix.lower()=='.pdf':
            from pypdf import PdfReader
            reader=PdfReader(path);pages=[page.extract_text() or '' for page in reader.pages]
        elif path.suffix.lower()=='.txt':pages=[path.read_text(encoding='utf-8-sig')]
        else:raise ValueError('Поддерживаются текстовые PDF и UTF-8 TXT.')
        if not pages or sum(len(p.strip()) for p in pages)<50:
            raise ValueError('Нет текстового слоя. Для скана сначала выполните OCR.')
        if sum(map(len,pages))>5_000_000:raise ValueError('Текст слишком большой для первой версии.')
        folder.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,folder/('source'+path.suffix.lower()))
        atomic_json(folder/'pages.json',pages)
        reference=dict(id=identity,pages=len(pages),format=path.suffix.lower())
        atomic_json(folder/'document.json',reference)
        return reference

    def excerpts(self,document_id,max_chars=12000):
        if not re.fullmatch('[a-f0-9]{24}',document_id):raise ValueError('Неверный документ.')
        pages=json.loads((self.root/'documents'/document_id/'pages.json').read_text(encoding='utf-8'))
        # Bounded extraction for rule review. The UI reports the coverage explicitly.
        result=[];remaining=max_chars
        for index,page in enumerate(pages):
            if remaining<100:break
            text=page[:min(1800,remaining)]
            if text.strip():result.append(dict(page=index+1,text=text));remaining-=len(text)
        return result,len(pages)

    def excerpt_batch(self,document_id,cursor=None,max_chars=3800):
        if not re.fullmatch('[a-f0-9]{24}',document_id):raise ValueError('Неверный документ.')
        pages=json.loads((self.root/'documents'/document_id/'pages.json').read_text(encoding='utf-8'))
        cursor=cursor or dict(page=1,offset=0);page=int(cursor['page'])-1;offset=int(cursor['offset'])
        if page<0 or offset<0:raise ValueError('Неверная позиция выдержки.')
        result=[];remaining=max_chars
        while page<len(pages) and remaining:
            text=pages[page][offset:offset+remaining]
            if text:result.append(dict(page=page+1,text=text));remaining-=len(text);offset+=len(text)
            if offset>=len(pages[page]):page+=1;offset=0
            else:break
        return result,len(pages),(dict(page=page+1,offset=offset) if page<len(pages) else None)

    def retrieve(self,profile_id,query,max_chars,version=1):
        cards=self.profile(profile_id,version)['rules'];terms=set(re.findall(r'\w{3,}',query.casefold()))
        ranked=sorted(cards,key=lambda c:len(terms & set(re.findall(r'\w{3,}',json.dumps(c,ensure_ascii=False).casefold()))),reverse=True)
        result=[];size=0
        for card in ranked:
            length=len(json.dumps(card,ensure_ascii=False))
            if size+length<=max_chars:result.append(deepcopy(card));size+=length
        return result

    def save_draft(self,document_id,cards,title='Новый профиль'):
        reference=json.loads((self.root/'documents'/document_id/'document.json').read_text(encoding='utf-8'))
        if not isinstance(cards,list) or not 1<=len(cards)<=200:raise ValueError('Нужно от 1 до 200 правил.')
        ids=set()
        for card in cards:
            if (not isinstance(card,dict) or not re.fullmatch('[a-z0-9-]{1,40}',card.get('id',''))
                or card['id'] in ids or not 1<=int(card['page_start'])<=int(card['page_end'])<=reference['pages']
                or any(not isinstance(card.get(k),str) or len(card[k])>700 for k in ('instruction','applicability','example'))):
                raise ValueError('Непроверяемое правило или ссылка на страницу.')
            card['document_id']=document_id;ids.add(card['id'])
        identity=uuid.uuid4().hex
        atomic_json(self.root/'drafts'/f'{identity}.json',dict(id=identity,version=1,title=title[:100],rules=cards))
        return identity

    def activate_profile(self,draft_id):
        if not re.fullmatch('[a-f0-9]{32}',draft_id):raise ValueError('Неверный черновик.')
        data=json.loads((self.root/'drafts'/f'{draft_id}.json').read_text(encoding='utf-8'))
        atomic_json(self.root/'profiles'/f'{draft_id}-1.json',data)
        return dict(id=draft_id,version=1,title=data['title'])
