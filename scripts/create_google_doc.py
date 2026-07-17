#!/usr/bin/env python3
"""
Markdown → Google Doc с форматированием
Часть скилла qualitative-analysis

Использование:
  python create_google_doc.py --input <path.md> --title "Название документа"

Авторизация Google:
  Нужен OAuth-токен с доступом к Google Docs + Drive.
  Путь к токену задаётся переменной окружения GWS_TOKEN_PATH
  (по умолчанию: ~/.config/gws/token_docs.json).
  Как получить токен — см. README.md, раздел «Настройка Google».

Форматирование:
  - H1/H2/H3 → HEADING_1/2/3
  - **текст** → жирный
  - *текст* и «цитата» → курсив
  - Таблицы → текст в строку (NotebookLM не возвращает HTML-таблицы)
"""

import os
import re
import argparse
import sys
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/documents']
TOKEN_PATH = os.environ.get(
    "GWS_TOKEN_PATH",
    os.path.expanduser("~/.config/gws/token_docs.json"),
)


def parse_args():
    parser = argparse.ArgumentParser(description="Создать Google Doc из Markdown")
    parser.add_argument("--input", required=True, help="Путь к .md файлу")
    parser.add_argument("--title", required=True, help="Название Google Doc")
    return parser.parse_args()


def get_credentials():
    if not os.path.exists(TOKEN_PATH):
        sys.stderr.write(
            f"\n❌ OAuth-токен не найден: {TOKEN_PATH}\n"
            "   Задай путь через GWS_TOKEN_PATH или создай токен — см. README.md.\n\n"
        )
        sys.exit(1)
    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(TOKEN_PATH, 'w') as f:
                f.write(creds.to_json())
    return creds


def parse_markdown(md_text):
    """
    Парсим Markdown → список сегментов с типами и inline-разметкой
    """
    segments = []
    lines = md_text.split('\n')
    i = 0

    while i < len(lines):
        line = lines[i]

        if line.startswith('### '):
            segments.append({'type': 'heading3', 'text': line[4:].strip()})
        elif line.startswith('## '):
            segments.append({'type': 'heading2', 'text': line[3:].strip()})
        elif line.startswith('# '):
            segments.append({'type': 'heading1', 'text': line[2:].strip()})
        elif line.strip() == '---':
            segments.append({'type': 'hr', 'text': ''})
        elif line.strip().startswith('|') and line.strip().endswith('|'):
            if re.match(r'^\|[\s\-\|:]+\|$', line.strip()):
                i += 1
                continue
            cells = [c.strip() for c in line.strip().split('|')[1:-1]]
            segments.append({'type': 'table_row', 'cells': cells})
        elif line.strip() == '':
            segments.append({'type': 'empty', 'text': ''})
        else:
            segments.append({'type': 'normal', 'text': line})

        i += 1

    return segments


def strip_inline(text):
    """Убираем inline Markdown для получения чистого текста"""
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'\*(.+?)\*', r'\1', text)
    text = re.sub(r'`(.+?)`', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)
    return text


def build_plain_text(segments):
    """Собираем весь текст для вставки в документ"""
    lines = []
    prev_type = None

    for seg in segments:
        t = seg['type']

        if t == 'empty':
            if prev_type not in ('empty', 'hr'):
                lines.append('')
        elif t == 'hr':
            lines.append('')
        elif t in ('heading1', 'heading2', 'heading3'):
            lines.append(strip_inline(seg['text']))
        elif t == 'table_row':
            row_text = ' | '.join([strip_inline(c) for c in seg['cells']])
            lines.append(row_text)
        elif t == 'normal':
            lines.append(strip_inline(seg['text']))

        prev_type = t

    return '\n'.join(lines)


def build_plain_lines(segments):
    """Строим список (тип, текст) параллельно с реальными параграфами"""
    plain_lines = []
    prev_type = None

    for seg in segments:
        t = seg['type']

        if t == 'empty':
            if prev_type not in ('empty', 'hr'):
                plain_lines.append(('empty', ''))
        elif t == 'hr':
            plain_lines.append(('hr', ''))
        elif t in ('heading1', 'heading2', 'heading3'):
            plain_lines.append((t, strip_inline(seg['text'])))
        elif t == 'table_row':
            row_text = ' | '.join([strip_inline(c) for c in seg['cells']])
            plain_lines.append(('normal', row_text))
        elif t == 'normal':
            plain_lines.append(('normal', strip_inline(seg['text'])))

        prev_type = t

    return plain_lines


def build_formatting_requests(segments, doc_id, service):
    """
    Строим запросы на форматирование:
    1. Заголовки H1/H2/H3
    2. Жирный текст (из ** **)
    3. Курсив для цитат (строки с «» или начинающиеся с >)
    """
    doc = service.documents().get(documentId=doc_id).execute()
    content = doc.get('body', {}).get('content', [])

    paragraphs = []
    for elem in content:
        if 'paragraph' in elem:
            paragraphs.append(elem['paragraph'])

    requests = []
    plain_lines = build_plain_lines(segments)

    style_map = {
        'heading1': 'HEADING_1',
        'heading2': 'HEADING_2',
        'heading3': 'HEADING_3',
    }

    for idx, (line_type, line_text) in enumerate(plain_lines):
        if idx >= len(paragraphs):
            break

        para = paragraphs[idx]
        elements = para.get('elements', [])
        if not elements:
            continue

        start_idx = elements[0].get('startIndex', 1)
        end_idx = elements[-1].get('endIndex', start_idx)

        # Заголовки
        if line_type in style_map:
            requests.append({
                'updateParagraphStyle': {
                    'range': {'startIndex': start_idx, 'endIndex': end_idx},
                    'paragraphStyle': {'namedStyleType': style_map[line_type]},
                    'fields': 'namedStyleType'
                }
            })

    return requests


def build_bold_italic_requests(segments, doc_id, service):
    """
    Находим позиции жирного и курсивного текста
    и применяем форматирование
    """
    doc = service.documents().get(documentId=doc_id).execute()
    content = doc.get('body', {}).get('content', [])

    # Собираем все параграфы с их startIndex
    paragraphs = []
    for elem in content:
        if 'paragraph' in elem:
            para = elem['paragraph']
            elements = para.get('elements', [])
            if elements:
                start = elements[0].get('startIndex', 0)
                paragraphs.append((start, para))

    requests = []
    plain_lines = build_plain_lines(segments)

    for idx, (line_type, line_text) in enumerate(plain_lines):
        if idx >= len(paragraphs) or line_type in ('heading1', 'heading2', 'heading3', 'hr', 'empty'):
            continue

        # Получаем оригинальный текст сегмента (с разметкой)
        orig_segments = [s for s in segments if s['type'] == line_type]
        # Находим оригинальный text для этой строки
        orig_text = None
        for seg in segments:
            if seg['type'] == line_type and strip_inline(seg.get('text', '')) == line_text:
                orig_text = seg.get('text', '')
                break

        if not orig_text or idx >= len(paragraphs):
            continue

        para_start = paragraphs[idx][0]

        # Ищем жирный текст ** **
        for m in re.finditer(r'\*\*(.+?)\*\*', orig_text):
            # Находим позицию в чистом тексте
            before_bold = strip_inline(orig_text[:m.start()])
            bold_text = m.group(1)
            char_start = para_start + len(before_bold)
            char_end = char_start + len(bold_text)

            requests.append({
                'updateTextStyle': {
                    'range': {'startIndex': char_start, 'endIndex': char_end},
                    'textStyle': {'bold': True},
                    'fields': 'bold'
                }
            })

        # Курсив для строк с цитатами («...»)
        if '«' in line_text and '»' in line_text:
            for m in re.finditer(r'«(.+?)»', line_text):
                before = line_text[:m.start()]
                char_start = para_start + len(before)
                char_end = char_start + len(m.group(0))
                requests.append({
                    'updateTextStyle': {
                        'range': {'startIndex': char_start, 'endIndex': char_end},
                        'textStyle': {'italic': True},
                        'fields': 'italic'
                    }
                })

    return requests


def apply_requests_in_batches(service, doc_id, requests, batch_size=15):
    """Применяем запросы порциями (лимит API)"""
    if not requests:
        return
    for i in range(0, len(requests), batch_size):
        batch = requests[i:i + batch_size]
        service.documents().batchUpdate(
            documentId=doc_id,
            body={'requests': batch}
        ).execute()


def main():
    args = parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"❌ Файл не найден: {args.input}")
        sys.exit(1)

    print("=" * 60)
    print("📄 СОЗДАНИЕ GOOGLE DOC")
    print("=" * 60)

    # Читаем Markdown
    print(f"\n📖 Читаю файл: {input_path.name}")
    md_text = input_path.read_text(encoding="utf-8")
    print(f"   {len(md_text)} символов")

    # Парсим
    segments = parse_markdown(md_text)
    plain_text = build_plain_text(segments)
    print(f"   {len(segments)} сегментов → {len(plain_text)} символов текста")

    # Авторизация
    print("\n🔐 Авторизация Google...")
    creds = get_credentials()
    service = build('docs', 'v1', credentials=creds)
    print("   ✅ ОК")

    # Создаём документ
    print(f"\n📝 Создаю документ...")
    doc = service.documents().create(body={'title': args.title}).execute()
    doc_id = doc['documentId']
    doc_url = f"https://docs.google.com/document/d/{doc_id}/edit"
    print(f"   ✅ ID: {doc_id}")

    # Вставляем текст
    print("\n✍️  Вставляю текст...")
    service.documents().batchUpdate(
        documentId=doc_id,
        body={'requests': [{'insertText': {'text': plain_text, 'location': {'index': 1}}}]}
    ).execute()
    print("   ✅ Текст вставлен")

    # Применяем заголовки
    print("\n🎨 Применяю заголовки H1/H2/H3...")
    heading_requests = build_formatting_requests(segments, doc_id, service)
    print(f"   {len(heading_requests)} заголовков")
    apply_requests_in_batches(service, doc_id, heading_requests)
    print("   ✅ Заголовки применены")

    # Применяем жирный + курсив
    print("\n✨ Применяю жирный текст и курсив для цитат...")
    try:
        style_requests = build_bold_italic_requests(segments, doc_id, service)
        print(f"   {len(style_requests)} запросов стиля")
        apply_requests_in_batches(service, doc_id, style_requests, batch_size=10)
        print("   ✅ Стили применены")
    except Exception as e:
        print(f"   ⚠️  Стили пропущены (не критично): {e}")

    print(f"\n{'=' * 60}")
    print("✅ ГОТОВО!")
    print(f"{'=' * 60}")
    print(f"\n🔗 {doc_url}\n")

    return doc_url


if __name__ == "__main__":
    main()
