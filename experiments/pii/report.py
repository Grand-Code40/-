"""Standalone, local HTML comparison report; no external assets or requests."""
import csv
from datetime import datetime
import hashlib
import html
import json
from pathlib import Path
import shutil

from evaluate_values import POLICY, reevaluate

ROOT = Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01')
NAMES = {'metrika': 'Metrika GLiNER2.5 RU', 'nym': 'Nym v3 compact ONNX', 'llaim': 'LLAIM v2.3'}
ORDER = ['metrika', 'nym', 'llaim']


def esc(value):
    return html.escape(str(value))


def gold_markup(text, spans):
    pieces, offset = [], 0
    for span in spans:
        pieces += [esc(text[offset:span['start']]), '<mark title="'+esc(span['label'])+'">',
                   esc(text[span['start']:span['end']]), '</mark>']
        offset = span['end']
    pieces.append(esc(text[offset:]))
    return ''.join(pieces)


def main():
    raw = (ROOT/'data'/'corpus.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    corpus = json.loads(raw)
    reports = {name: reevaluate(json.loads((ROOT/'results'/name/'benchmark.json').read_text(encoding='utf-8'))) for name in ORDER}
    assert all(r['corpus_sha256'] == digest for r in reports.values())
    assert all(len(r['cases']) == len(corpus['cases']) for r in reports.values())
    for suffix in ('html', 'csv', 'json'):
        current = ROOT/'reports'/f'comparison.{suffix}'
        previous = ROOT/'reports'/f'comparison-v1.{suffix}'
        if current.exists() and not previous.exists():
            shutil.copyfile(current, previous)
    for name, report in reports.items():
        report['evaluation_source_sha256'] = hashlib.sha256((ROOT/'results'/name/'benchmark.json').read_bytes()).hexdigest()
        report['evaluation_code_sha256'] = hashlib.sha256((Path(__file__).parent/'evaluate_values.py').read_bytes()).hexdigest()
        (ROOT/'results'/name/'evaluation-v2.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    summary_rows = []
    for name in ORDER:
        r, s = reports[name], reports[name]['summary']
        assert s['fully_hidden'] + s['partially_hidden'] + s['missed'] == s['gold_entities']
        summary_rows.append({'model': NAMES[name], 'gold_entities': s['gold_entities'],
                             'accepted_entities': s['accepted_entities'],
                             'accepted_entity_fraction': s['accepted_entity_fraction'],
                             'fully_hidden': s['fully_hidden'], 'partial': s['partially_hidden'],
                             'missed': s['missed'], 'extra_characters': s['extra_characters'],
                             'character_recall': s['character_recall'], 'character_precision': s['character_precision'],
                             'negative_examples_changed': s['negative_examples_changed'],
                             'negative_examples': s['negative_examples'], 'load_seconds': r['load_seconds'],
                             'corpus_seconds': s['inference_seconds'],
                             'transcript_median_seconds': r['transcript_median_seconds'],
                             'process_peak_mib': r['process_peak_rss_bytes']/1024**2})
    summary = {'created_at': datetime.now().astimezone().isoformat(), 'corpus_sha256': digest,
               'evaluation_policy': POLICY,
               'cases': len(corpus['cases']), 'summary': summary_rows,
               'scope': 'Experimental CPU comparison, 8 threads; original minute transcript plus synthetic probes.',
               'caveats': ['Small hand-written set, not an independent benchmark.',
                           'Compare fully hidden entities and over-redaction together.',
                           'User policy v2: partial masking is accepted; only fully exposed annotated identifiers are failures.',
                           'Generic address field labels and the neutral word года do not need masking; their values still do.',
                           'Nym uses its compact mixed-precision ONNX model, not the whole CLI rules pipeline.',
                           'LLAIM uses the author boundary postprocessor; Metrika uses author labels and threshold 0.5.',
                           'No model tuning or additional regex detectors on this evaluation set.']}
    (ROOT/'reports'/'comparison.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (ROOT/'reports'/'comparison.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary_rows[0]))
        writer.writeheader()
        writer.writerows(summary_rows)
    cards = []
    for row in summary_rows:
        cards.append('<tr>'+''.join('<td>'+esc(value)+'</td>' for value in [
            row['model'], f'{row["accepted_entities"]}/{row["gold_entities"]}', row['fully_hidden'], row['partial'], row['missed'],
            row['extra_characters'], f'{row["negative_examples_changed"]}/{row["negative_examples"]}',
            f'{row["corpus_seconds"]:.2f} с', f'{row["transcript_median_seconds"]:.3f} с',
            f'{row["process_peak_mib"]:.0f} МиБ'])+'</tr>')
    cases_html = []
    for index, case in enumerate(corpus['cases']):
        originals = '<article><h3>Оригинал; эталон выделен</h3><p>'+gold_markup(case['text'], case['gold'])+'</p></article>'
        for name in ORDER:
            item = reports[name]['cases'][index]
            assert item['id'] == case['id'] and item['text'] == case['text']
            s = item['score']
            counts = f'Зачтено: {s["accepted_entities"]}/{s["gold_entities"]}; полностью скрыто: {s["fully_hidden"]}; частично: {s["partially_hidden"]}; полностью открыто: {s["missed"]}; лишних букв/цифр: {s["extra_characters"]}.'
            originals += '<article><h3>'+esc(NAMES[name])+'</h3><p>'+esc(item['masked'])+'</p><small>'+esc(counts)+'</small></article>'
        cases_html.append('<details id="'+esc(case['id'])+'"'+(' open' if case['group'] == 'actual' else '')+'><summary>'+esc(case['id']+' · '+case['group'])+'</summary><div class="cases">'+originals+'</div></details>')
    category_rows = []
    categories = sorted({s['label'] for c in corpus['cases'] for s in c['gold']})
    for label in categories:
        total = sum(s['label'] == label for c in corpus['cases'] for s in c['gold'])
        values = [label, total]
        for name in ORDER:
            count = sum(s['label'] == label for c in reports[name]['cases']
                        for s in c['score']['fully_hidden_entities'] + c['score']['partial_entities'])
            values.append(f'{count}/{total}')
        category_rows.append('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in values)+'</tr>')
    links = ''.join('<li><a href="../results/'+name+'/transcript.anonymized.txt">'+esc(NAMES[name])+': наша транскрипция</a></li>' for name in ORDER)
    failures = []
    for name in ORDER:
        entries = []
        for case in reports[name]['cases']:
            missed = case['score']['missed_entities']
            if missed:
                values = '; '.join(case['text'][s['start']:s['end']] for s in missed)
                entries.append('<li><a href="#'+esc(case['id'])+'">'+esc(case['id'])+'</a>: '+esc(values)+'</li>')
        failures.append('<h3>'+esc(NAMES[name])+'</h3><ul>'+''.join(entries)+'</ul>')
    page = '''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Сравнение обезличивания русского текста</title><style>
body{font:16px/1.5 system-ui,Segoe UI,sans-serif;margin:32px auto;padding:0 24px;max-width:1440px;color:#1e293b;background:#f8fafc}
h1{font-size:30px}h2{margin-top:32px}h3{font-size:15px;margin:0 0 12px}table{border-collapse:collapse;width:100%;background:white}
td,th{padding:10px;border:1px solid #cbd5e1;text-align:left;vertical-align:top}th{background:#e2e8f0}.scroll{overflow:auto}
details{border:1px solid #cbd5e1;margin:12px 0;background:white;border-radius:6px}summary{padding:12px;cursor:pointer;font-weight:600}
.cases{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;padding:12px}article{padding:12px;background:#f1f5f9;border-radius:4px}
article p{white-space:pre-wrap;overflow-wrap:anywhere}mark{background:#fde68a}small{color:#475569}code{overflow-wrap:anywhere}
@media(max-width:1000px){.cases{grid-template-columns:1fr 1fr}}@media(max-width:600px){.cases{grid-template-columns:1fr}body{padding:0 12px}}
</style><h1>Сравнение обезличивания русского текста</h1>
<p>Эксперимент от 1 ноября 2026 года. Один CPU, 8 потоков, последовательные прогоны. '''+str(len(corpus['cases']))+''' текстов:
50 синтетических примеров и готовая минутная транскрипция. Набор размечен и зафиксирован до получения ответов моделей.</p>
<p><strong>Оценка v2 по уточнённому критерию пользователя:</strong> ошибка — только полностью открытый идентификатор.
Если скрыта хотя бы часть его значимых букв или цифр, фрагмент засчитывается. Отдельно показано полное и частичное скрытие.
Единица оценки — исходный размеченный фрагмент: ФИО, адрес, отдельный номер и т. п.</p>
<p>Обозначения «город», «улица», «дом», «квартира», их сокращения, «переулок» и слово «года» внутри даты можно сохранять или скрывать.
Конкретные названия городов и улиц, номера, почтовые индексы и значения дат остаются значимыми.
Лишние замены — буквы и цифры вне эталонных фрагментов. Изменённый чистый текст — пример без размеченных идентификаторов, где модель сделала ненужную замену.</p>
<p>Критерий пересчитан после уточнения пользователя по тем же сохранённым ответам. Модели повторно не запускались, их настройки, ответы и замеры времени не менялись.
Это небольшой пробный набор, результаты нельзя переносить на любые документы.</p>
<div class="scroll"><table><thead><tr><th>Модель</th><th>Зачтено</th><th>Скрыто полностью</th><th>Скрыто частично</th><th>Полностью открыто — ошибки</th><th>Лишних букв/цифр</th><th>Изменено чистых текстов</th><th>Все тексты</th><th>Наша транскрипция, медиана</th><th>Пик памяти процесса</th></tr></thead><tbody>'''+''.join(cards)+'''</tbody></table></div>
<p>Время распознавания измерено после загрузки и одного прогрева. Медиана — три повтора нашей транскрипции; дополнительные повторы дали те же фрагменты.
Память включает Python и библиотеки. Объём файлов модели не равен потреблению RAM.</p>
<h2>Что осталось полностью открытым</h2>'''+''.join(failures)+'''
<h2>Зачтено по типам: полное или частичное скрытие</h2><table><tr><th>Тип</th><th>Всего</th><th>Metrika</th><th>Nym</th><th>LLAIM</th></tr>'''+''.join(category_rows)+'''</table>
<h2>Готовые тексты</h2><ul>'''+links+'''</ul>
<h2>Как сравнивали</h2><p>Скрываем прямые идентификаторы людей. Названия компаний и должности не входят в этот эксперимент; соответствующие метки исключены одинаково.
Общие даты, длительности и технические числа должны сохраняться. Остальные сырые предсказания доступны в benchmark.json для каждой модели.</p>
<p>Metrika: авторские метки и порог 0,5. LLAIM: авторский алгоритм BIO и исправление границ. Nym: компактная ONNX-модель и BIO-декодирование;
это сравнение моделей, а не всей CLI-системы Nym с её правилами. Дополнительные регулярные выражения не добавлялись, пороги под этот набор не подбирались.</p>
<p>Корпус SHA-256: <code>'''+digest+'''</code>. Подробные числа: <a href="comparison.csv">CSV</a>, <a href="comparison.json">JSON</a>.
<a href="comparison-v1.html">Исходный отчёт со строгим совпадением границ</a>. Новые оценки каждого примера сохранены в evaluation-v2.json рядом с исходными benchmark.json.</p>
<h2>Все примеры рядом</h2>'''+''.join(cases_html)+'''</html>'''
    (ROOT/'reports'/'comparison.html').write_text(page, encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
