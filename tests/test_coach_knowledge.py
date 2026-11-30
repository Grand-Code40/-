import json
from pathlib import Path
import tempfile
from coach_fixtures import scratch
import unittest
from coach_knowledge import KnowledgeStore


class KnowledgeTests(unittest.TestCase):
    def test_portions_advance_through_whole_page_without_dropping_text(self):
        with scratch() as folder:
            root=Path(folder);source=root/'long.txt';content='Раздел о прошлом опыте. '*400
            source.write_text(content,encoding='utf-8');store=KnowledgeStore(root/'library')
            ref=store.import_document(source);cursor=dict(page=1,offset=0);seen=''
            for _ in range(30):
                batch,total,cursor=store.excerpt_batch(ref['id'],cursor,1000)
                seen+=''.join(x['text'] for x in batch)
                if cursor is None:break
            self.assertEqual(seen,content);self.assertEqual(total,1)

    def test_search_budget_and_builtin_sources_traceable(self):
        with scratch() as folder:
            store=KnowledgeStore(Path(folder))
            cards=store.retrieve('mom-test','вчера случай время затраты',1000)
            self.assertTrue(cards)
            self.assertLessEqual(sum(len(json.dumps(c,ensure_ascii=False)) for c in cards),1000)
            self.assertTrue(all(1<=c['page_start']<=c['page_end']<=120 for c in cards))

    def test_import_does_not_mutate_profile(self):
        with scratch() as folder:
            root=Path(folder);source=root/'source.txt';source.write_text('Полезный текст о прошлом опыте. '*10,encoding='utf-8')
            store=KnowledgeStore(root/'library');before=store.profile('mom-test',1)
            reference=store.import_document(source)
            self.assertEqual(store.profile('mom-test',1),before)
            self.assertEqual(reference['pages'],1)
            self.assertNotIn(str(source),json.dumps(reference))
