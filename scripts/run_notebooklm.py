#!/usr/bin/env python3
"""
Универсальный запрос к NotebookLM
Часть скилла qualitative-analysis

⚠️  ТРЕБУЕТ локального Python-клиента NotebookLM (неофициальный, у NotebookLM нет
    публичного API). Если у тебя его нет — используй РУЧНОЙ ПУТЬ из README.md:
    вставь промпт в NotebookLM вручную → скопируй ответ → собери Google Doc.

Путь к пакету задаётся переменной окружения NOTEBOOKLM_PKG_PATH
(папка, внутри которой лежит модуль `notebooklm`).

Использование:
  python run_notebooklm.py --notebook-id <ID> --prompt-file <path> --output <path>
  python run_notebooklm.py --notebook-id <ID> --prompt-file <path> --output <path> --validate-only
"""

import asyncio
import argparse
import os
import sys
from pathlib import Path
from datetime import datetime

# Путь к локальному пакету notebooklm (задаётся через окружение)
_pkg_path = os.environ.get("NOTEBOOKLM_PKG_PATH")
if _pkg_path:
    sys.path.insert(0, _pkg_path)

try:
    from notebooklm import NotebookLMClient
    from notebooklm.auth import AuthTokens
except ImportError:
    sys.stderr.write(
        "\n❌ Модуль `notebooklm` не найден.\n"
        "   У NotebookLM нет официального API — этот скрипт использует локальный\n"
        "   неофициальный клиент. Задай путь к нему:\n"
        "       export NOTEBOOKLM_PKG_PATH=/путь/к/папке-с-модулем-notebooklm\n"
        "   ЛИБО используй ручной путь из README.md (без скрипта).\n\n"
    )
    sys.exit(1)


def parse_args():
    parser = argparse.ArgumentParser(description="Запрос к NotebookLM")
    parser.add_argument("--notebook-id", required=True, help="ID блокнота NotebookLM")
    parser.add_argument("--prompt-file", help="Путь к файлу с промптом")
    parser.add_argument("--prompt", help="Промпт напрямую (альтернатива --prompt-file)")
    parser.add_argument("--output", required=True, help="Путь для сохранения raw output")
    parser.add_argument("--validate-only", action="store_true", help="Только проверить источники, не запускать анализ")
    parser.add_argument("--retries", type=int, default=3, help="Количество попыток при ошибке (по умолчанию: 3)")
    return parser.parse_args()


async def validate_sources(client, notebook_id):
    """Проверяет источники в блокноте и выводит таблицу"""
    print("\n📋 Проверяю источники в блокноте...")
    try:
        sources = await client.sources.list(notebook_id=notebook_id)
        if not sources:
            print("   ⚠️  Источники не найдены! Загрузите источники в NotebookLM перед запуском.")
            return False

        print(f"\n   Найдено источников: {len(sources)}\n")
        print(f"   {'№':<4} {'Название':<50} {'Слов':>8}")
        print(f"   {'-'*4} {'-'*50} {'-'*8}")

        empty_sources = []
        for i, source in enumerate(sources, 1):
            name = getattr(source, 'title', None) or getattr(source, 'name', 'Без названия')
            words = getattr(source, 'word_count', None) or getattr(source, 'words', 0) or 0
            status = "⚠️" if words < 100 else "✅"
            print(f"   {i:<4} {str(name)[:50]:<50} {words:>6} {status}")
            if words < 100:
                empty_sources.append(name)

        if empty_sources:
            print(f"\n   ⚠️  ВНИМАНИЕ: {len(empty_sources)} источника(ов) содержат мало текста:")
            for s in empty_sources:
                print(f"      - {s}")
            print("   Рекомендация: вставьте текст вручную через '+' → 'Текст' в NotebookLM")

        return True

    except Exception as e:
        print(f"   ⚠️  Не удалось получить список источников: {e}")
        print("   Продолжаем без валидации...")
        return True  # Продолжаем даже если валидация недоступна


async def ask_notebooklm(client, notebook_id, prompt, retries=3):
    """Запрашивает анализ у NotebookLM с повторными попытками"""
    for attempt in range(1, retries + 1):
        if attempt > 1:
            print(f"   🔄 Попытка {attempt} из {retries}...")
            await asyncio.sleep(30)

        try:
            result = await client.chat.ask(
                notebook_id=notebook_id,
                question=prompt,
            )

            if not result.answer or len(result.answer.strip()) < 100:
                if attempt < retries:
                    print(f"   ⚠️  Получен пустой/короткий ответ. Повтор через 30 сек...")
                    continue
                else:
                    print(f"   ❌ После {retries} попыток — ответ пустой")
                    print("   Попробуйте запустить промпт вручную в браузере NotebookLM")
                    return None

            return result.answer

        except asyncio.TimeoutError:
            if attempt < retries:
                print(f"   ⚠️  Таймаут (>120 сек). Повтор...")
            else:
                print("   ❌ Таймаут после всех попыток")
                print("   Попробуйте запустить промпт вручную в браузере NotebookLM")
                return None

        except Exception as e:
            if attempt < retries:
                print(f"   ⚠️  Ошибка: {e}. Повтор...")
            else:
                raise


async def main():
    args = parse_args()

    # Читаем промпт
    prompt = None
    if not args.validate_only:
        if args.prompt_file:
            prompt_path = Path(args.prompt_file)
            if not prompt_path.exists():
                print(f"❌ Файл промпта не найден: {args.prompt_file}")
                sys.exit(1)
            prompt = prompt_path.read_text(encoding="utf-8")
        elif args.prompt:
            prompt = args.prompt
        else:
            print("❌ Укажите --prompt-file или --prompt")
            sys.exit(1)

    print("=" * 60)
    print("🔍 КАЧЕСТВЕННЫЙ АНАЛИЗ — NotebookLM")
    print("=" * 60)
    print(f"   Блокнот: {args.notebook_id}")

    # Авторизация
    print("\n🔐 Загружаю авторизацию...")
    auth = await AuthTokens.from_storage()

    async with NotebookLMClient(auth) as client:

        # Шаг 1: Валидация источников
        print("\n[1/3] Проверка источников")
        ok = await validate_sources(client, args.notebook_id)
        if not ok:
            sys.exit(1)

        if args.validate_only:
            print("\n✅ Валидация завершена")
            return

        # Шаг 2: Запрос анализа
        print(f"\n[2/3] Запрашиваю анализ у NotebookLM")
        print("   ⏳ Ожидаю ответ (30-90 сек)...")

        answer = await ask_notebooklm(client, args.notebook_id, prompt, retries=args.retries)

        if not answer:
            sys.exit(1)

        print(f"   ✅ Ответ получен — {len(answer)} символов")

        # Шаг 3: Сохранение
        print(f"\n[3/3] Сохраняю raw output")
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(f"# RAW NotebookLM Output\n")
            f.write(f"**Дата:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")
            f.write(f"**Notebook ID:** {args.notebook_id}\n\n")
            f.write("---\n\n")
            f.write(answer)

        print(f"   ✅ Сохранено: {output_path}")
        print(f"\n{'=' * 60}")
        print("✅ АНАЛИЗ ЗАВЕРШЁН")
        print(f"{'=' * 60}\n")


if __name__ == "__main__":
    asyncio.run(main())
