#!/usr/bin/env python3
"""
login.py — запускается ОДИН РАЗ на твоём маке.

Открывает браузер, ты вручную логинишься на Kwork (вводишь пароль,
проходишь капчу — всё руками, как обычно). После входа возвращаешься
сюда в терминал и жмёшь Enter. Скрипт сохранит твою сессию в файл
kwork_auth.json — его потом кладём на сервер, и монитор работает
"залогиненным тобой", не зная ни пароля, ни кук.

Когда сессия протухнет (монитор начнёт присылать 'нужен релогин') —
просто запусти этот скрипт снова и перезалей kwork_auth.json на сервер.
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

AUTH_FILE = Path(__file__).parent / "kwork_auth.json"
START_URL = "https://kwork.ru/projects"


def main() -> None:
    with sync_playwright() as p:
        # headless=False — окно видимое, чтобы ты мог войти руками.
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(START_URL)

        print("\n" + "=" * 60)
        print("  1. В открывшемся браузере залогинься на Kwork.")
        print("  2. Убедись, что видишь ленту заказов (ты вошёл).")
        print("  3. Вернись сюда и нажми Enter.")
        print("=" * 60)
        input("\nНажми Enter, когда залогинился... ")

        context.storage_state(path=str(AUTH_FILE))
        print(f"\nСессия сохранена: {AUTH_FILE}")
        print("Теперь этот файл нужен монитору (monitor.py).")
        browser.close()


if __name__ == "__main__":
    main()
