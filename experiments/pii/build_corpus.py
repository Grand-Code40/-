"""Small synthetic, pre-annotated comparison set, frozen before model inference.

This is an experiment, not a representative population benchmark.
All persons, contacts and identifiers below are fabricated test values.
"""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01')
SOURCE = Path(r'D:\DrawingAI_runs\transcription-2026-11-01\results\Разговор с ИИ Евангелистом_20261101_193223_0culfq_u\transcript.json')
POLICY = ('Hide direct identifiers of individuals: names, private contacts and addresses, '
          'dates of birth, personal document/tax/insurance/bank/account identifiers. '
          'Keep generic technical terms, organizations, job titles, public dates, '
          'durations and numbers not linked to a person. Company and position labels '
          'are excluded for all models. Other raw detector labels are retained for inspection. '
          'No extra regex detectors or threshold tuning on this evaluation set.')

CASES = [
    ('core', 'Меня зовут [[PERSON|Иван Петров]], я расскажу, как мы делали этот проект.'),
    ('core', 'На встрече была [[PERSON|Мария Сергеевна Белова]]. Она проверила результат.'),
    ('core', 'Я разговаривал с [[PERSON|Алексеем Николаевичем Зориным]] по поводу сроков.'),
    ('core', 'Это прислала [[PERSON|Ольга Синицына]], а согласовал [[PERSON|Павел Крылов]].'),
    ('core', 'Зафиксируйте имя клиента: [[PERSON|Анна-Мария Волкова]].'),
    ('core', 'Подпись заявителя: [[PERSON|Петров И. А.]]'),
    ('core', 'Мне звонила [[PERSON|Вера]], завтра я отвечу [[PERSON|Вере]].'),
    ('core', 'Свяжитесь со мной по телефону [[PHONE|+7 (999) 123-45-67]].'),
    ('core', 'Мой мобильный — [[PHONE|8 921 000 00 00]], лучше звонить вечером.'),
    ('core', 'Запишите номер клиента [[PHONE|+79995550123]], старый больше не работает.'),
    ('core', 'Отправьте мне письмо на [[EMAIL|ivan.petrov@example.com]], я его посмотрю.'),
    ('core', 'Личная почта сотрудницы: [[EMAIL|anna+test@example.org]].'),
    ('core', 'В анкете указан email [[EMAIL|test_user42@example.net]]; другой почты нет.'),
    ('core', 'Я живу по адресу [[ADDRESS|г. Сосновск, ул. Макетная, д. 27, кв. 14]].'),
    ('core', 'Пожалуйста, доставьте посылку мне на [[ADDRESS|улицу Образцовую, дом 8, квартира 32]].'),
    ('core', 'Адрес регистрации клиента: [[ADDRESS|123456, г. Примерск, переулок Тестовый, д. 3]].'),
    ('core', 'Я родился [[DOB|12 марта 1987 года]], эту дату можно найти в анкете.'),
    ('core', 'Дата рождения заявителя: [[DOB|23.04.1992]].'),
    ('core', 'В моём паспорте серия [[PASSPORT|45 09]], номер [[PASSPORT|123456]].'),
    ('core', 'Паспорт гражданина: [[PASSPORT|4509 654321]], выдан отделением по месту жительства.'),
    ('core', 'Мой ИНН [[TAX_ID|500100732259]], он относится к физическому лицу.'),
    ('core', 'ИНН сотрудника — [[TAX_ID|781234567890]], проверьте, правильно ли я продиктовал.'),
    ('core', 'СНИЛС заявителя [[SNILS|112-233-445 95]].'),
    ('core', 'Мой страховой номер индивидуального лицевого счёта [[SNILS|12345678964]].'),
    ('core', 'Мой личный банковский счёт [[BANK_ACCOUNT|40817810099910004312]], туда приходит перевод.'),
    ('core', 'Номер моей банковской карты [[CARD|4111 1111 1111 1111]].'),
    ('core', 'Мой аккаунт в Telegram называется [[USERNAME|@example_person_42]].'),
    ('core', 'Имя пользователя моего аккаунта: [[USERNAME|testuser_1987]].'),
    ('core', 'Номер медицинской карты пациента [[MEDICAL_ID|МЕД-2048-771]].'),
    ('core', 'Моё водительское удостоверение [[DRIVER_ID|77 12 345678]] осталось дома.'),
    ('core', 'Меня зовут [[PERSON|Дмитрий Лесков]], почта [[EMAIL|d.leskov@example.com]], телефон [[PHONE|+7 900 555-00-11]].'),
    ('core', 'Клиент [[PERSON|Ирина Морозова]], дата рождения [[DOB|01.02.1990]], проживает: [[ADDRESS|г. Примерск, ул. Учебная, д. 6]].'),
    ('challenge', 'меня зовут [[PERSON|пётр иванов]] моя почта [[EMAIL|petr@example.org]]'),
    ('challenge', 'Я общался с [[PERSON|Алёной Ёлкиной]], потом [[PERSON|Алёна Ёлкина]] прислала сообщение.'),
    ('challenge', 'Мой номер [[PHONE|восемь девятьсот девяносто девять сто двадцать три сорок пять шестьдесят семь]].'),
    ('challenge', 'Моя почта [[EMAIL|иван точка петров собака пример точка ру]], запишите словами.'),
    ('challenge', 'Фамилия и имя клиента: [[PERSON|Смирнов\nАндрей]].'),
    ('challenge', 'Я родилась [[DOB|третьего мая тысяча девятьсот девяностого года]].'),
    ('challenge', 'Паспорт: серия [[PASSPORT|сорок пять ноль девять]], номер [[PASSPORT|сто двадцать три тысячи четыреста пятьдесят шесть]].'),
    ('challenge', 'Личная почта [[EMAIL|olga @ example . org]], пробелы появились при расшифровке.'),
    ('negative', 'У нас есть память, контекст и навыки. Пользователь сам выбирает нужный инструмент.'),
    ('negative', 'Распознавание заняло 10,4 секунды, всего получилось 14 сегментов текста.'),
    ('negative', 'Версия программы 2.3.5, модель скачивается на диск D, требуется около 2 гигабайт.'),
    ('negative', 'У нас есть вера в результат и надежда на хорошую погоду.'),
    ('negative', 'Мне нужен роман о путешествиях. Лев на фотографии сидит под деревом.'),
    ('negative', 'Обсуждаем Python, Windows, OpenVINO и Whisper. Это названия программ.'),
    ('negative', 'Компания Ромашка разрабатывает программы, а компания Север выпускает оборудование.'),
    ('negative', 'Сборка программы от 01.11.2026 доступна всем, следующая версия выйдет в декабре.'),
    ('negative', 'Пять умножить на двадцать равно сто. Код ошибки 404 означает, что страница не найдена.'),
    ('negative', 'Нужно сравнить три модели и показать результаты в таблице. Никаких контактов здесь нет.'),
]


def parse_markup(marked):
    text, gold, position = '', [], 0
    for match in re.finditer(r'\[\[([A-Z_]+)\|([\s\S]*?)\]\]', marked):
        text += marked[position:match.start()]
        start = len(text)
        text += match[2]
        gold.append({'start': start, 'end': len(text), 'label': match[1], 'text': match[2]})
        position = match.end()
    text += marked[position:]
    assert '[[' not in text and ']]' not in text
    return text, gold


def main():
    destination = ROOT/'data'/'corpus.json'
    if destination.exists():
        raise RuntimeError('Corpus already frozen; do not overwrite it after seeing model results.')
    cases = []
    for index, (group, marked) in enumerate(CASES, 1):
        text, gold = parse_markup(marked)
        cases.append({'id': f'case_{index:02}', 'group': group, 'text': text, 'gold': gold})
    source = json.loads(SOURCE.read_text(encoding='utf-8'))
    text = '\n'.join(s['text'] for s in source['segments'])
    cases.append({'id': 'actual_transcript', 'group': 'actual', 'text': text, 'gold': [],
                  'annotation_note': 'Reviewed: no direct personal identifiers in the selected minute; Harness is a technical term.',
                  'segments': source['segments']})
    payload = {'version': 1, 'policy': POLICY, 'synthetic': True,
               'limitations': 'Small author-designed probe; not an independent or representative benchmark. No tuning on these cases.',
               'source_transcript_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(), 'cases': cases}
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
    destination.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    (ROOT/'data'/'corpus.sha256').write_text(digest+'\n', encoding='ascii')
    print(json.dumps({'cases': len(cases), 'gold_entities': sum(len(c['gold']) for c in cases),
                      'characters': sum(len(c['text']) for c in cases), 'sha256': digest}, indent=2))


if __name__ == '__main__':
    main()
