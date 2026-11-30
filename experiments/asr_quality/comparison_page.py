"""Build an offline listening page with genuine model outputs and TXT downloads."""
import argparse
import base64
import copy
import hashlib
import html
import json
from pathlib import Path
import re
import shutil

ROOT = Path(r'D:\DrawingAI_runs\asr-model-comparison-2026-11-02')
OUT = ROOT / 'review'
MODELS = [
    {'key': 'whisper', 'name': 'Whisper', 'detail': 'large-v3-turbo · INT8 · Intel Arc'},
    {'key': 'gigaam', 'name': 'GigaAM v3', 'detail': 'E2E RNNT · CPU'},
    {'key': 'nvidia', 'name': 'NVIDIA Nemotron', 'detail': '3.5 ASR · 0.6B Q8 · Intel Arc (Vulkan)'},
]


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else None


def load_results():
    models = {}
    whisper = read(ROOT / 'results/whisper/recognition.json')
    if whisper:
        models['whisper'] = {r['id']: {'text': r['aligned_text'], 'seconds': r['metadata']['recognition_seconds'],
                                     'audio_sha256': r['sha256']}
                             for r in whisper['samples']}
    for name in ['gigaam', 'nvidia']:
        data = read(ROOT / f'results/{name}.json')
        if data:
            models[name] = {row['id']: row for row in data['samples']}
    return models


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--require-complete', action='store_true')
    args = parser.parse_args()
    if args.require_complete:
        for path in [ROOT / 'results/whisper/recognition.json', ROOT / 'results/gigaam.json', ROOT / 'results/nvidia.json']:
            report = read(path)
            if not report or report.get('complete') is not True or report.get('failures'):
                raise ValueError(f'Model run not complete: {path}')
    manifest = read(ROOT / 'manifest.json')
    models = load_results()
    OUT.mkdir(exist_ok=True)
    for folder in ['media', 'inputs', 'fonts', 'texts']:
        (OUT / folder).mkdir(exist_ok=True)
    for source in (ROOT / 'fonts').iterdir():
        shutil.copyfile(source, OUT / 'fonts' / source.name)
    data = []
    for sample in manifest['samples']:
        source_audio = Path(sample['local_audio_path'])
        if hashlib.sha256(source_audio.read_bytes()).hexdigest() != sample['sha256']:
            raise ValueError('Input audio changed')
        source = ROOT / sample['media']
        shutil.copyfile(source, OUT / sample['media'])
        row = {key: sample[key] for key in ['id', 'title', 'media', 'kind', 'reference', 'has_reference',
                                          'duration_seconds', 'source_description']}
        row['source_url'] = sample.get('source_url', '')
        row['reference_url'] = sample.get('reference_url', '')
        row['selection_note'] = sample.get('selection_note', '')
        row['results'] = {}
        if row['has_reference']:
            reference_file = f'texts/{row["id"]}-reference.txt'
            (OUT / reference_file).write_text(row['reference'] + '\n', encoding='utf-8-sig')
            row['reference_file'] = reference_file
        for model in MODELS:
            result = models.get(model['key'], {}).get(sample['id'])
            if not result:
                if args.require_complete:
                    raise ValueError(f'Missing result: {model["key"]}/{sample["id"]}')
                continue
            if result.get('audio_sha256') != sample['sha256']:
                raise ValueError(f'Result belongs to different audio: {model["key"]}/{sample["id"]}')
            if not result['text'].strip():
                raise ValueError('Unexpected empty transcript')
            name = f'texts/{sample["id"]}-{model["key"]}.txt'
            (OUT / name).write_text(result['text'].strip() + '\n', encoding='utf-8-sig')
            row['results'][model['key']] = {**result, 'file': name}
        data.append(row)
    payload = json.dumps({'samples': data, 'models': MODELS}, ensure_ascii=False).replace('<', '\\u003c')
    page = TEMPLATE.replace('__DATA__', payload)
    (OUT / 'index.html').write_text(page, encoding='utf-8')
    (OUT / 'comparison-data.json').write_text(json.dumps({'samples': data, 'models': MODELS}, ensure_ascii=False, indent=2), encoding='utf-8')
    # A portable alternative: one HTML file, with no local server or sibling files.
    def data_uri(path, mime):
        return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    portable = copy.deepcopy(data)
    for sample in portable:
        media_file = OUT / sample['media']
        sample['media_name'] = media_file.name
        sample['media'] = data_uri(media_file, 'video/mp4' if sample['kind'] == 'video' else 'audio/wav')
        if sample['has_reference']:
            reference_file = OUT / sample['reference_file']
            sample['reference_download'] = reference_file.name
            sample['reference_file'] = data_uri(reference_file, 'text/plain;charset=utf-8')
        for result in sample['results'].values():
            text_file = OUT / result['file']
            result['download_name'] = text_file.name
            result['file'] = data_uri(text_file, 'text/plain;charset=utf-8')
    portable_payload = json.dumps({'samples': portable, 'models': MODELS}, ensure_ascii=False).replace('<', '\\u003c')
    portable_page = TEMPLATE.replace('__DATA__', portable_payload)
    for font in ['IBMPlexSans-Regular.ttf', 'IBMPlexSans-SemiBold.ttf']:
        portable_page = portable_page.replace('fonts/' + font, data_uri(OUT / 'fonts' / font, 'font/ttf'))
    portable_page = portable_page.replace('href="comparison-data.json"', 'href="' + data_uri(OUT / 'comparison-data.json', 'application/json') + '"')
    portable_page += '\n<!-- IBM Plex Sans license:\n' + (OUT / 'fonts/LICENSE.txt').read_text(encoding='utf-8') + '\n-->\n'
    (OUT / 'Сравнение.html').write_text(portable_page, encoding='utf-8')
    ready = sum(len(s['results']) for s in data)
    print(f'PAGE READY: {OUT / "index.html"}; {ready}/{len(data)*3} genuine outputs')


TEMPLATE = r'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Сравнение транскрипции</title>
<style>
@font-face{font-family:Plex;src:url('fonts/IBMPlexSans-Regular.ttf')}@font-face{font-family:Plex;src:url('fonts/IBMPlexSans-SemiBold.ttf');font-weight:600}
:root{color-scheme:dark;--bg:#171b21;--panel:#101419;--line:#424b59;--text:#edf0f3;--muted:#acb5c2;--accent:#aecbf2}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:17px/1.6 Plex,'Segoe UI',sans-serif}::selection{background:#375279;color:#fff}a{color:var(--accent);text-underline-offset:4px}a:hover{color:#fff}button,select{font:inherit}button,select,.button{background:var(--panel);border:1px solid #6a7788;color:var(--text);padding:9px 15px;border-radius:2px}button{cursor:pointer}button:hover,.button:hover{background:#263241}a:focus-visible,button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:4px}main{max-width:1560px;margin:auto;padding:30px 42px 50px}header{display:flex;align-items:baseline;justify-content:space-between;gap:24px;border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:26px}h1{font-size:30px;line-height:1.2;letter-spacing:-.025em;font-weight:600;margin:0}header p{margin:0;color:var(--muted);font-size:15px}.sourcebar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:20px}.sourcebar label{color:var(--muted);font-size:15px}select{min-width:300px;max-width:100%}.media-row{display:grid;grid-template-columns:minmax(0,760px) 1fr;gap:32px;align-items:start}.player video{display:block;width:100%;max-height:360px;background:#000;border:1px solid var(--line)}.player audio{width:100%;margin:20px 0}h2{font-size:19px;line-height:1.4;margin:0 0 8px;font-weight:600}.source-info{padding-top:2px}.source-info p{margin:10px 0 15px;color:var(--muted);font-size:15px;max-width:60ch}.links{display:flex;gap:18px;flex-wrap:wrap;font-size:15px}.reference{margin:24px 0;border-top:1px solid var(--line);padding-top:16px}.reference summary{cursor:pointer;font-weight:600}.reference p{max-width:100ch;margin:12px 0;font-size:17px}.columns{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));margin-top:30px;border-top:1px solid var(--line)}.model{padding:23px 26px 0;min-width:0}.model:first-child{padding-left:0}.model:last-child{padding-right:0}.model+.model{border-left:1px solid var(--line)}.model h2{font-size:23px;margin:0 0 3px;letter-spacing:-.02em}.detail{color:var(--muted);font-size:14px;min-height:24px}.model-nav{display:flex;align-items:center;gap:18px;margin:14px 0 20px;font-size:14px}.model-nav .time{color:var(--muted);margin-left:auto;font-variant-numeric:tabular-nums}.transcript{font-size:18px;line-height:1.72;overflow-wrap:anywhere}.transcript p{margin:0 0 19px}.pending{color:var(--muted);padding-top:20px}.foot{border-top:1px solid var(--line);margin-top:32px;padding-top:18px;font-size:14px;color:var(--muted)}.foot p{max-width:110ch;margin:8px 0}.status{min-height:24px;font-size:14px;color:var(--accent)}[hidden]{display:none!important}button:disabled{opacity:.55;cursor:default}.mobile-label{display:none}
@media(min-width:1700px){main{padding-top:40px}.player video{max-height:400px}}
@media(max-width:900px){main{padding:22px}header{display:block}header p{margin-top:10px}.media-row{grid-template-columns:1fr;gap:20px}.columns{grid-template-columns:1fr}.model,.model:first-child,.model:last-child{padding:22px 0}.model+.model{border-left:0;border-top:1px solid var(--line)}.detail{min-height:0}.model-nav{margin-bottom:14px}.transcript{max-width:75ch}.sourcebar{align-items:stretch;flex-direction:column}select{min-width:0;width:100%}}
@media print{body{background:white;color:black}header p,.detail,.foot,.source-info p{color:#333}.sourcebar,video,audio,button,.model-nav{display:none}.columns{display:block}.model+.model{border:0}.model{padding:18px 0!important}.transcript{font-size:12pt}.reference p{font-size:12pt}}
</style></head><body><main>
<header><h1>Сравнение транскрипции</h1><p>Одна запись · три модели · тексты рядом</p></header>
<div class="sourcebar"><label for="sample">Запись</label><select id="sample"></select><button id="reload" type="button">Обновить результаты</button></div>
<section class="media-row" aria-label="Исходная запись"><div class="player" id="player"></div><div class="source-info"><h2 id="source-title"></h2><p id="source-note"></p><div class="links" id="source-links"></div><p>Слушайте запись и сравнивайте тексты ниже. «Два» и «2» считаем равнозначными; важны сохранённые слова и смысл.</p><p id="reference-note"></p></div></section>
<details class="reference" id="reference-box" open><summary>Эталонный текст из набора данных</summary><p id="reference-text"></p><a id="reference-download" download>Скачать эталон TXT</a></details>
<section class="columns" id="columns" aria-label="Результаты трёх моделей"></section>
<div class="status" id="status" role="status" aria-live="polite"></div>
<details class="foot"><summary>Как получено сравнение</summary><p>Всем моделям передано одно и то же моноаудио 16 кГц. Тексты не исправлены редактором или другой языковой моделью. Абзацы добавлены только для чтения. Эта подборка предназначена для прослушивания, а не для общего рейтинга точности.</p><p>Whisper работает через установленную программу на Intel Arc с VAD. GigaAM работает на CPU; минутная запись разделена по участкам низкой громкости на части до 24 секунд без пропуска аудио. NVIDIA — компактная Nemotron 3.5 ASR Streaming 0.6B, а не большая модель Transcribe 30B. Её режим запуска указан возле результата. Разные движки и настройки влияют на скорость.</p><p>Время Whisper и GigaAM — распознавание после загрузки модели. Для NVIDIA, если указано «весь запуск», включена загрузка модели. Это не замер скорости полного приложения с обезличиванием. Здесь показан текст распознавания для сравнения; страница хранится локально, в Google Диск ничего не отправляется.</p><p>Публичные аудиопримеры и ручные эталоны: <a href="https://github.com/snakers4/open_stt" target="_blank" rel="noopener">OpenSTT</a>, Anna Slizhikova, Alexander Veysov, Diliara Nurtdinova, Dmitry Voronin; ручная разметка ActiveBC. Лицензия <a href="https://github.com/snakers4/open_stt/blob/master/LICENSE" target="_blank" rel="noopener">CC-BY-NC</a>. У видеофрагментов из ваших записей нет проверенного текстового эталона.</p><p><a href="comparison-data.json" download>Данные сравнения JSON</a></p></details>
</main><script id="comparison-data" type="application/json">__DATA__</script>
<script>
const data=JSON.parse(document.getElementById('comparison-data').textContent);
const el=id=>document.getElementById(id), select=el('sample');
for(const s of data.samples){const o=document.createElement('option');o.value=s.id;o.textContent=s.title;select.append(o)}
function link(label,url,download=false){const a=document.createElement('a');a.textContent=label;a.href=url;if(download)a.download=typeof download==='string'?download:'';return a}
function paragraphs(text){const sentences=text.split(/(?<=[.!?])\s+/u);let out=[],current='';for(const s of sentences){if(current.length>300){out.push(current);current=''}current+=(current?' ':'')+s}if(current.trim())out.push(current.trim());return out}
async function copyText(text){try{await navigator.clipboard.writeText(text);el('status').textContent='Текст скопирован'}catch(e){el('status').textContent='Браузер не разрешил копирование. Используйте ссылку TXT.'}}
function render(id){const sample=data.samples.find(s=>s.id===id)||data.samples[0];select.value=sample.id;history.replaceState(null,'','#'+sample.id);el('status').textContent='';const media=document.createElement(sample.kind==='video'?'video':'audio');media.controls=true;media.preload='metadata';media.src=sample.media;media.setAttribute('aria-label',sample.source_description);el('player').replaceChildren(media);el('source-title').textContent=sample.source_description;el('source-note').textContent='Длительность: '+sample.duration_seconds.toLocaleString('ru-RU')+' с'+(sample.selection_note?' · '+sample.selection_note:'');const links=el('source-links');links.replaceChildren(link(sample.kind==='video'?'Скачать видео MP4':'Скачать запись WAV',sample.media,sample.media_name||true));if(sample.source_url)links.append(link('Первоисточник',sample.source_url));el('reference-note').textContent=sample.has_reference?'Ниже — исходный ручной эталон. Он сохраняет повторы и особенности устной речи.':'У этого видео нет проверенного текстового эталона. Ориентируйтесь на звучащую речь.';el('reference-box').hidden=!sample.has_reference;el('reference-text').textContent=sample.reference;el('reference-download').href=sample.reference_file||'#';el('reference-download').download=sample.reference_download||'';el('columns').replaceChildren();for(const model of data.models){const col=document.createElement('article');col.className='model';const h=document.createElement('h2');h.textContent=model.name;const detail=document.createElement('div');detail.className='detail';detail.textContent=model.detail;col.append(h,detail);const result=sample.results[model.key];if(!result){const p=document.createElement('p');p.className='pending';p.textContent='Результат ещё не готов. Модель не запускалась на этой записи.';col.append(p)}else{const nav=document.createElement('div');nav.className='model-nav';nav.append(link('Скачать TXT',result.file,result.download_name||true));const b=document.createElement('button');b.type='button';b.textContent='Копировать';b.onclick=()=>copyText(result.text);nav.append(b);if(result.seconds!=null){const t=document.createElement('span');t.className='time';t.textContent=result.seconds.toLocaleString('ru-RU',{maximumFractionDigits:1})+' с'+(result.includes_load?' · весь запуск':'');nav.append(t)}col.append(nav);const body=document.createElement('div');body.className='transcript';for(const ptext of paragraphs(result.text)){const p=document.createElement('p');p.textContent=ptext;body.append(p)}col.append(body)}el('columns').append(col)}}
select.addEventListener('change',()=>render(select.value));el('reload').onclick=()=>location.reload();render(location.hash.slice(1));
</script></body></html>'''


if __name__ == '__main__':
    main()
