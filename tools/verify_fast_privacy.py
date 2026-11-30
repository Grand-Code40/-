"""Compare weights, buffers and outputs before adopting a faster loader."""
import gc
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from privacy import Metrika


def fingerprint(model):
    import torch
    result=hashlib.sha256()
    for kind,items in [('state',model.state_dict().items()),('buffers',model.named_buffers())]:
        for name,tensor in items:
            result.update((kind+name+str(tensor.shape)+str(tensor.dtype)).encode())
            result.update(memoryview(tensor.detach().contiguous().view(-1).view(torch.uint8).numpy()).cast('B'))
    return result.hexdigest()


def main():
    import torch
    from gliner2 import AutoExtractor
    from transformers import AutoTokenizer
    examples=[
        'Меня зовут Иван Петров. Телефон +7 (999) 123-45-67. Почта ivan.petrov@example.com.',
        'Мы обсудили планы работы и договорились встретиться после обеда.',
        'Я живу в Москве на улице Ленина, дом 15. Меня зовут Сергей Иванов.',
    ]
    segments=[{'start':i*10,'end':(i+1)*10,'text':text} for i,text in enumerate(examples)]
    model_dir=Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01\models\metrika')
    # Keep an explicit pre-optimization baseline after production adopts the fast loader.
    torch.set_num_threads(8)
    torch.set_num_interop_threads(1)
    detector=Metrika.__new__(Metrika)
    detector.torch=torch
    detector.emit=lambda **event: None
    began=time.perf_counter()
    detector.tokenizer=AutoTokenizer.from_pretrained(str(model_dir),local_files_only=True)
    detector.model=AutoExtractor.from_pretrained(str(model_dir)).to('cpu').eval()
    baseline_load=time.perf_counter()-began
    expected=detector.anonymize(segments)
    original=fingerprint(detector.model)
    tokenization=[detector.tokenizer(t,return_offsets_mapping=True,add_special_tokens=False) for t in examples]
    del detector.model
    gc.collect()
    # Production sets the interop limit at process startup; avoid resetting it
    # after the baseline already performed parallel inference in this process.
    from unittest.mock import patch
    with patch.object(torch,'set_num_interop_threads'):
        optimized=Metrika(model_dir)
    optimized_load=optimized.load_seconds
    assert fingerprint(optimized.model)==original,'Weights or buffers changed'
    tokenizer=optimized.tokenizer
    assert [tokenizer(t,return_offsets_mapping=True,add_special_tokens=False) for t in examples]==tokenization
    actual=optimized.anonymize(segments)
    assert actual==expected,'Anonymization output changed'
    report={'status':'passed','baseline_load_after_imports':round(baseline_load,3),
            'optimized_load_after_imports':round(optimized_load,3),
            'weights_and_buffers_identical':True,'tokenization_identical':True,
            'anonymization_identical':True,'replacements':actual[1]}
    (ROOT/'reports/fast-privacy-check.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
