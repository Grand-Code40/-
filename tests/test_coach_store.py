from pathlib import Path
import tempfile
from coach_fixtures import scratch
import unittest
from unittest.mock import patch
import coach_store
from coach_store import CoachStore
from coach_types import RawSegment,SafeSegment
from coach_state import CoachState


class StoreTests(unittest.TestCase):
    def test_waiting_for_agent_does_not_export_the_old_fixed_questionnaire(self):
        with scratch() as folder:
            result=CoachStore(Path(folder),'s').finish(CoachState('s').snapshot(),'partial')
            content=result.read_text(encoding='utf-8')
            self.assertIn('Список ещё не составлен.',content)
            self.assertNotIn('Контекст работы —',content)

    def test_disk_failure_does_not_publish_complete_txt(self):
        with scratch() as folder:
            store=CoachStore(Path(folder),'s');original=coach_store.atomic_json
            def fail_status(path,data):
                if Path(path).name=='status.json':raise OSError('disk full')
                return original(path,data)
            with patch.object(coach_store,'atomic_json',side_effect=fail_status):
                with self.assertRaises(OSError):store.finish(CoachState('s').snapshot(),'complete')
            self.assertEqual(list((Path(folder)/'Транскрипции').glob('*.txt')),[])

    def test_raw_rejected_safe_saved_and_partial_named(self):
        with scratch() as folder:
            store=CoachStore(Path(folder),'s')
            with self.assertRaises(TypeError):store.append_safe(RawSegment('s','1','mic',0,1,'raw secret'))
            store.append_safe(SafeSegment('s','1','unknown',0,1,'[ИМЯ_1]',1))
            result=store.finish(CoachState('s').snapshot(),'partial')
            self.assertTrue(result.exists())
            content=''.join(p.read_text(encoding='utf-8') for p in Path(folder).rglob('*') if p.is_file())
            self.assertNotIn('raw secret',content);self.assertIn('partial',content)
