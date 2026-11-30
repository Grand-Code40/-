"""Write a self-contained, attributed comparison of the public test samples."""
import argparse
import csv
import html
import json
import os
from pathlib import Path

from score import aggregate, validated_privacy, validate_recognition


def pct(value):
    return '—' if value is None else f'{value * 100:.1f}%'


def markup_alignment(operations, side):
    chunks = []
    for operation in operations:
        value = operation[side]
        if not value:
            continue
        chunks.append(f'<span class="{operation["op"]}">{html.escape(value)}</span>')
    return ' '.join(chunks)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('recognition', type=Path)
    parser.add_argument('--probe-vad', type=Path)
    parser.add_argument('--probe-no-vad', type=Path)
    args = parser.parse_args()
    root = args.recognition.parent
    recognition_bytes = args.recognition.read_bytes()
    data = json.loads(recognition_bytes)
    validate_recognition(data)
    privacy_path = root / 'privacy.json'
    privacy = json.loads(privacy_path.read_text(encoding='utf-8')) if privacy_path.exists() else {'samples': []}
    rows = data['samples']
    masked = validated_privacy(privacy, recognition_bytes, {s['id'] for s in rows}) if privacy_path.exists() else {}
    summary = {'samples': len(rows), 'failures': data['failures'],
               'audio_seconds': sum(r['metadata']['audio_seconds'] for r in rows),
               'native': aggregate([r['native_score'] for r in rows]),
               'aligned': aggregate([r['aligned_score'] for r in rows]),
               'alignment_added_errors': sum(r['native_vs_aligned']['word_errors'] for r in rows),
               'privacy_replacements': sum(r['replacement_count'] for r in masked.values()),
               'asr_wall_seconds': data['total_wall_seconds'],
               'asr_model_load_seconds': sum(r['metadata']['model_load_seconds'] for r in rows),
               'recognition_seconds': sum(r['metadata']['recognition_seconds'] for r in rows),
               'vad_seconds': sum(r['metadata']['vad_seconds'] for r in rows),
               'diarization_seconds': sum(r['metadata']['diarization_seconds'] for r in rows),
               'privacy_seconds': sum(r['seconds'] for r in masked.values()),
               'privacy_load_seconds': privacy.get('load_seconds'), 'datasets': {}}
    group = lambda row: row['dataset'] + ' / ' + row.get('domain', row.get('split', ''))
    for name in sorted({group(r) for r in rows}):
        subset = [r for r in rows if group(r) == name]
        summary['datasets'][name] = {'samples': len(subset),
                                     'audio_seconds': sum(r['metadata']['audio_seconds'] for r in subset),
                                     **aggregate([r['aligned_score'] for r in subset])}
    probe_html = ''
    if bool(args.probe_vad) != bool(args.probe_no_vad):
        raise ValueError('Provide both diagnostic runs')
    if args.probe_vad:
        probe_reports = [json.loads(p.read_bytes()) for p in (args.probe_vad, args.probe_no_vad)]
        for probe in probe_reports:
            validate_recognition(probe)
            if len(probe['samples']) != 1 or probe['failures']:
                raise ValueError('Expected one successfully completed long-form probe')
        a, b = (p['samples'][0] for p in probe_reports)
        if a['sha256'] != b['sha256'] or a['reference'] != b['reference']:
            raise ValueError('Diagnostic runs must use identical audio and reference')
        if not probe_reports[0]['settings']['vad_enabled'] or probe_reports[1]['settings']['vad_enabled']:
            raise ValueError('Diagnostic VAD flags are reversed')
        summary['long_probe'] = {'audio_seconds': a['duration_seconds'], 'included_in_primary_wer': False,
                                 'vad_wer': a['aligned_score']['wer'], 'no_vad_wer': b['aligned_score']['wer'],
                                 'construction': 'Same 16 OpenSTT clips with 2s silence; unrelated topics, not a natural meeting.'}
        probe_html = f'''<h2>Отдельная проверка пауз и длинного входа</h2><p>Те же 16 OpenSTT клипов склеены в фиксированном порядке с паузами по 2 секунды: {a['duration_seconds']:.2f} с. Это искусственная последовательность разных тем. Она не входит в таблицу выше и не заменяет естественную встречу.</p>
<table><tr><th>Условие</th><th>WER</th><th>Пропуски</th><th>Замены</th></tr><tr><td>Текущий фильтр пауз</td><td>{pct(a['aligned_score']['wer'])}</td><td>{a['aligned_score']['deletions']}</td><td>{a['aligned_score']['substitutions']}</td></tr><tr><td>Без вырезания пауз</td><td>{pct(b['aligned_score']['wer'])}</td><td>{b['aligned_score']['deletions']}</td><td>{b['aligned_score']['substitutions']}</td></tr></table>
<p>В этом контрольном прогоне удаление пауз ухудшило результат. Возможная причина — изменение границ внутренних окон распознавания; это гипотеза, а не установленный механизм. Один искусственный файл не доказывает, что фильтр вреден на всех встречах. В обоих вариантах распределение по спикерам не изменило слов самого распознавателя. По этому тесту настройки приложения автоматически не менялись.</p>'''
    (root / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (root / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['id', 'dataset', 'duration_seconds', 'reference',
                                                   'native_text', 'aligned_text', 'anonymized_text',
                                                   'wer', 'cer', 'substitutions', 'deletions', 'insertions',
                                                   'privacy_replacements', 'source_url'])
        writer.writeheader()
        for row in rows:
            writer.writerow({**{key: row.get(key, '') for key in ('id', 'dataset', 'duration_seconds', 'reference',
                                                                 'native_text', 'aligned_text', 'source_url')},
                             **{key: row['aligned_score'][key] for key in ('wer', 'cer', 'substitutions', 'deletions', 'insertions')},
                             'anonymized_text': masked.get(row['id'], {}).get('text', ''),
                             'privacy_replacements': masked.get(row['id'], {}).get('replacement_count', '')})
    table = ''.join(f'<tr><td>{html.escape(name)}</td><td>{r["samples"]}</td><td>{r["audio_seconds"]:.1f} с</td>'
                    f'<td>{pct(r["wer"])}</td><td>{pct(r["cer"])}</td><td>{r["substitutions"]} / {r["deletions"]} / {r["insertions"]}</td></tr>'
                    for name, r in summary['datasets'].items())
    cards = []
    for row in rows:
        score = row['aligned_score']
        audio = Path(os.path.relpath(row['local_audio_path'], root)).as_posix()
        after = masked.get(row['id'])
        cards.append(f'''<article><h2>{html.escape(row['id'])} <small>{html.escape(row['dataset'])} · {row['duration_seconds']:.1f} с</small></h2>
<audio controls preload="none" src="{html.escape(audio, quote=True)}"></audio>
<p class="metrics">WER {pct(score['wer'])} · CER {pct(score['cer'])} · замен / пропусков / вставок: {score['substitutions']} / {score['deletions']} / {score['insertions']}</p>
<div class="pair"><section><h3>Эталон</h3><p>{html.escape(row['reference'])}</p></section><section><h3>Наша транскрипция до обезличивания</h3><p>{html.escape(row['aligned_text'])}</p></section></div>
<details><summary>Сравнение нормализованных слов</summary><div class="pair"><p>{markup_alignment(score['alignment'], 'reference')}</p><p>{markup_alignment(score['alignment'], 'hypothesis')}</p></div></details>
<details><summary>Текст самой модели и обезличивание</summary><h3>До разделения по спикерам</h3><p>{html.escape(row['native_text'])}</p>
<h3>После Metrika · {after['replacement_count'] if after else 'не выполнено'} замен</h3><p>{html.escape(after['text']) if after else ''}</p></details>
<footer><a href="{html.escape(row['source_url'], quote=True)}">Источник</a> · {html.escape(row['license'])} · {html.escape(row['reference_provenance'])}</footer></article>''')
    document = f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Проверка качества транскрипции — 2 ноября 2026</title><style>
body{{font:16px/1.55 Segoe UI,Arial,sans-serif;color:#171b22;background:#f2f3f5;margin:0}}main{{max-width:1160px;margin:auto;padding:36px 24px}}h1{{font-size:32px;line-height:1.2}}h2{{font-size:20px;margin:0 0 12px}}h3{{font-size:14px;text-transform:uppercase;letter-spacing:.03em;color:#56606d}}small{{font-size:13px;font-weight:400;display:block;color:#626b76}}table{{width:100%;border-collapse:collapse;background:white}}th,td{{border-bottom:1px solid #d5d9df;text-align:left;padding:10px}}th{{background:#202733;color:white}}article{{background:white;border:1px solid #cbd1d9;padding:24px;margin-top:24px}}.pair{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}p{{white-space:pre-wrap}}.metrics{{color:#465365;font-size:14px}}.substitute{{background:#ffe1a6}}.delete{{background:#ffd0d3;text-decoration:line-through}}.insert{{background:#c9e4ff}}details{{border-top:1px solid #ddd;padding:12px 0}}summary{{cursor:pointer}}footer{{font-size:12px;color:#6d7784}}a{{color:#184e86}}.notice{{border-left:4px solid #5c728e;padding:8px 16px;background:#e4e9ef}}@media(max-width:700px){{.pair{{grid-template-columns:1fr}}table{{font-size:12px}}main{{padding:16px}}}}
</style><main><h1>Проверка качества транскрипции</h1><p>{len(rows)} фрагментов · {summary['audio_seconds'] / 60:.2f} мин · русский язык · Whisper large-v3-turbo INT8, {'Silero VAD включён' if data['settings']['vad_enabled'] else 'VAD отключён'}, Nemotron{', Metrika' if masked else ' (обезличивание ещё не проверено)'}.</p>
<div class="notice">Это небольшая диагностическая выборка, а не официальный рейтинг моделей. Короткие фрагменты не проверяют поведение на двухчасовом разговоре. Оценка спикеров не проводится: в выбранных эталонах нет разметки участников. Скрытие персональных данных учитывается отдельно от ошибок распознавания.</div>
<h2>Ошибки распознавания</h2><p>WER — число заменённых, пропущенных и добавленных слов относительно количества слов эталона. CER — ошибки в символах без пробелов. Ниже — сумма ошибок, делённая на сумму слов; это не среднее процентов по записям.</p>
<table><thead><tr><th>Источник</th><th>Клипов</th><th>Аудио</th><th>WER</th><th>CER</th><th>Замены / пропуски / вставки</th></tr></thead><tbody>{table}
<tr><td><b>Всего</b></td><td>{len(rows)}</td><td>{summary['audio_seconds']:.1f} с</td><td><b>{pct(summary['aligned']['wer'])}</b></td><td>{pct(summary['aligned']['cer'])}</td><td>{summary['aligned']['substitutions']} / {summary['aligned']['deletions']} / {summary['aligned']['insertions']}</td></tr></tbody></table>
<p>Сбой обработки: {len(data['failures'])} клипов. WER посчитан по успешно обработанным; ошибки выполнения перечислены в recognition.json.</p>
<h2>Влияние этапов</h2><p>WER самой модели: {pct(summary['native']['wer'])}; после распределения текста по спикерам: {pct(summary['aligned']['wer'])}. Различий слов между этими этапами: {summary['alignment_added_errors']}. Обезличивание: {summary['privacy_replacements']} замен (это не оценка точности Metrika).</p>
{probe_html}
<h2>Правила сравнения</h2><p>Регистр, пунктуация, «ё/е» и повторные пробелы игнорируются. Цифры не переводятся в слова: «15» и «пятнадцать» считаются разными записями. Аббревиатуры, дефисы, написания иностранных слов и оговорки могут увеличивать WER без равнозначной потери смысла. Исходные строки показаны без исправлений.</p>
<h2>Время</h2><p>Распознавание, VAD и спикеры: {summary['asr_wall_seconds']:.1f} с, включая {summary['asr_model_load_seconds']:.1f} с загрузки Whisper. Обезличивание: {summary['privacy_seconds']:.1f} с + {privacy.get('load_seconds', 0):.1f} с загрузки Metrika. Whisper переиспользуется внутри каждого запуска тестовой пачки; Metrika загружается один раз на пачку, Nemotron — заново для каждого файла. В обычной программе загрузка происходит для каждой новой задачи. Это время данной выборки, не прогноз для двух часов.</p>
<p><a href="comparison.csv">Скачать таблицу CSV</a> · <a href="summary.json">Метрики JSON</a></p>
{''.join(cards)}</main></html>'''
    (root / 'report.html').write_text(document, encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
