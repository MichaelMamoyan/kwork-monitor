#!/usr/bin/env python3
"""
monitor.py — крутится постоянно (на сервере или на маке).

Каждые N секунд открывает ленту заказов Kwork под твоей сохранённой
сессией, достаёт свежие заказы, отсеивает по фильтру из config.json и
присылает новые подходящие тебе в Telegram — чтобы ты откликался первым.

Запуск:  python3 monitor.py
Остановка: Ctrl+C
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

HERE = Path(__file__).parent
CONFIG_FILE = HERE / "config.json"
AUTH_FILE = HERE / "kwork_auth.json"
SEEN_FILE = HERE / "seen.json"          # id уже отправленных заказов
DEBUG_HTML = HERE / "debug_projects.html"
PROJECTS_URL = "https://kwork.ru/projects"

# ---- in-page скрипт: достаёт карточки заказов из отрисованной страницы ----
# Ищем ссылки на /projects/<id>, поднимаемся к карточке, вытягиваем
# заголовок, бюджет и кусок текста. Селектор-независимо — переживает
# смену классов вёрстки Kwork.
EXTRACT_JS = r"""
() => {
  const out = [];
  const seen = new Set();
  document.querySelectorAll('a[href*="/projects/"]').forEach(a => {
    const href = a.getAttribute('href') || '';
    const m = href.match(/\/projects\/(\d+)/);
    if (!m) return;
    const id = m[1];
    if (seen.has(id)) return;
    const title = (a.textContent || '').trim();
    if (!title || title.length < 5) return;        // служебные ссылки мимо
    // поднимаемся к карточке — предку, в тексте которого есть цена "₽"
    let card = a;
    for (let i = 0; i < 7 && card.parentElement; i++) {
      card = card.parentElement;
      if (/₽/.test(card.textContent || '')) break;
    }
    const text = (card.textContent || '').replace(/\s+/g, ' ').trim();
    const bm = text.match(/до\s*([\d\s]+)\s*₽/) || text.match(/([\d\s]+)\s*₽/);
    const budget = bm ? parseInt(bm[1].replace(/\s/g, ''), 10) : null;
    seen.add(id);
    out.push({
      id,
      title,
      url: 'https://kwork.ru' + href.split('?')[0],
      budget,
      text: text.slice(0, 400)
    });
  });
  return out;
}
"""


def load_config() -> dict:
    cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    # на сервере (GitHub Actions) токен и chat_id приходят из секретов через env —
    # они перекрывают то, что в config.json
    import os
    if os.environ.get("KWORK_BOT_TOKEN"):
        cfg["telegram"]["bot_token"] = os.environ["KWORK_BOT_TOKEN"]
    if os.environ.get("KWORK_CHAT_ID"):
        cfg["telegram"]["chat_id"] = os.environ["KWORK_CHAT_ID"]
    tok = cfg["telegram"]["bot_token"]
    if not tok or "ВСТАВЬ" in tok:
        sys.exit("Впиши bot_token и chat_id в config.json (или задай секреты KWORK_BOT_TOKEN/KWORK_CHAT_ID).")
    return cfg


def load_seen() -> set:
    if SEEN_FILE.exists():
        try:
            return set(json.loads(SEEN_FILE.read_text()))
        except Exception:
            return set()
    return set()


def save_seen(seen: set) -> None:
    # держим последние 2000 id — чтобы файл не рос бесконечно
    SEEN_FILE.write_text(json.dumps(list(seen)[-2000:]), encoding="utf-8")


def send_telegram(cfg: dict, text: str) -> None:
    url = f"https://api.telegram.org/bot{cfg['telegram']['bot_token']}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": cfg["telegram"]["chat_id"],
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "false",
    }).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20).read()
    except Exception as e:
        print(f"[tg] ошибка отправки: {e}")


def matches(cfg: dict, p: dict) -> bool:
    f = cfg["filter"]
    hay = (p["title"] + " " + p["text"]).lower()
    if any(x.lower() in hay for x in f["exclude"]):
        return False
    if not any(x.lower() in hay for x in f["include"]):
        return False
    if p["budget"] is not None and p["budget"] < f.get("min_budget", 0):
        return False
    return True


def format_msg(p: dict) -> str:
    budget = f"\n💰 до {p['budget']:,} ₽".replace(",", " ") if p["budget"] else ""
    title = p["title"].replace("<", "&lt;").replace(">", "&gt;")
    return f"🆕 <b>{title}</b>{budget}\n\n{p['url']}"


def looks_logged_out(page) -> bool:
    # если на странице есть форма входа и нет ни одной ссылки на заказ —
    # сессия, скорее всего, протухла
    try:
        has_projects = page.query_selector('a[href*="/projects/"]') is not None
        return not has_projects
    except Exception:
        return True


def run() -> None:
    cfg = load_config()
    seen = load_seen()
    interval = int(cfg.get("poll_interval_sec", 90))

    if not AUTH_FILE.exists():
        sys.exit("Нет kwork_auth.json — сначала запусти login.py на маке.")

    print(f"Монитор запущен. Опрос каждые {interval} с. Ctrl+C для выхода.")
    first_cycle = True
    warned_logout = False

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(storage_state=str(AUTH_FILE))
        page = context.new_page()

        while True:
            try:
                page.goto(PROJECTS_URL, wait_until="domcontentloaded", timeout=45000)
                # ждём, пока JS отрисует хотя бы одну карточку
                try:
                    page.wait_for_selector('a[href*="/projects/"]', timeout=15000)
                except PWTimeout:
                    pass

                if looks_logged_out(page):
                    if not warned_logout:
                        send_telegram(cfg, "⚠️ Kwork: сессия протухла. Перезапусти login.py на маке и перезалей kwork_auth.json.")
                        warned_logout = True
                    print("[warn] похоже, разлогинило — жду релогина")
                    time.sleep(interval)
                    continue
                warned_logout = False

                projects = page.evaluate(EXTRACT_JS)

                # первый прогон: если карточек нет — сохраняем HTML для отладки
                if first_cycle and not projects:
                    DEBUG_HTML.write_text(page.content(), encoding="utf-8")
                    print(f"[debug] карточки не найдены, сохранил {DEBUG_HTML.name} — пришли его разработчику")

                # на ПЕРВОМ прогоне только запоминаем, что уже есть, но НЕ шлём —
                # иначе прилетит сразу вся лента
                new_hits = 0
                for p in projects:
                    if p["id"] in seen:
                        continue
                    seen.add(p["id"])
                    if first_cycle:
                        continue
                    if matches(cfg, p):
                        send_telegram(cfg, format_msg(p))
                        new_hits += 1
                        time.sleep(1)  # не долбить телеграм залпом

                save_seen(seen)
                stamp = time.strftime("%H:%M:%S")
                print(f"[{stamp}] заказов на странице: {len(projects)}, новых подходящих: {new_hits}")
                first_cycle = False

            except KeyboardInterrupt:
                raise
            except Exception as e:
                print(f"[err] {e} — переподключаюсь через 30 с")
                try:
                    context.close()
                    browser.close()
                except Exception:
                    pass
                time.sleep(30)
                browser = pw.chromium.launch(headless=True)
                context = browser.new_context(storage_state=str(AUTH_FILE))
                page = context.new_page()
                continue

            time.sleep(interval)


def run_once(cap: int = 15) -> None:
    """Один проход: прислать свежие подходящие заказы и выйти.
    Запуск: python3 monitor.py --once
    Удобно дёргать руками, когда садишься за отклики. Сервер не нужен."""
    cfg = load_config()
    seen = load_seen()
    first_time = not SEEN_FILE.exists()

    if not AUTH_FILE.exists():
        sys.exit("Нет kwork_auth.json — сначала запусти login.py на маке.")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(storage_state=str(AUTH_FILE))
        page = context.new_page()
        page.goto(PROJECTS_URL, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_selector('a[href*="/projects/"]', timeout=15000)
        except PWTimeout:
            pass

        if looks_logged_out(page):
            send_telegram(cfg, "⚠️ Kwork: сессия протухла. Запусти login.py на маке и обнови секрет KWORK_AUTH_B64 в GitHub.")
            browser.close()
            sys.exit("Похоже, сессия протухла — перезапусти login.py.")

        projects = page.evaluate(EXTRACT_JS)
        if not projects:
            DEBUG_HTML.write_text(page.content(), encoding="utf-8")
            print(f"Карточки не найдены — сохранил {DEBUG_HTML.name}, пришли его разработчику.")
            browser.close()
            return

        hits = []
        for p in projects:
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            if matches(cfg, p):
                hits.append(p)

        # шлём только новые подходящие (на первом запуске — не больше cap, чтобы не завалить)
        for p in hits[:cap]:
            send_telegram(cfg, format_msg(p))
            time.sleep(1)

        save_seen(seen)
        note = " (первый запуск — показал до %d самых свежих)" % cap if first_time else ""
        print(f"На странице заказов: {len(projects)}, новых подходящих отправлено: {min(len(hits), cap)}{note}")
        browser.close()


def run_for(duration_sec: int) -> None:
    """Один запуск опрашивает ленту несколько раз в течение duration_sec секунд.
    Для GitHub Actions: плотное покрытие внутри одного прогона, меньше 'пачек'.
    Запуск: python3 monitor.py --loop-for 240"""
    cfg = load_config()
    seen = load_seen()
    first_time = not SEEN_FILE.exists()
    interval = int(cfg.get("poll_interval_sec", 90))
    if not AUTH_FILE.exists():
        sys.exit("Нет kwork_auth.json — сначала login.py.")

    end = time.time() + duration_sec
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(storage_state=str(AUTH_FILE))
        page = context.new_page()
        warned = False
        while time.time() < end:
            try:
                page.goto(PROJECTS_URL, wait_until="domcontentloaded", timeout=45000)
                try:
                    page.wait_for_selector('a[href*="/projects/"]', timeout=15000)
                except PWTimeout:
                    pass
                if looks_logged_out(page):
                    if not warned:
                        send_telegram(cfg, "⚠️ Kwork: сессия протухла. Запусти login.py и обнови секрет KWORK_AUTH_B64.")
                        warned = True
                    break
                items = page.evaluate(EXTRACT_JS)
                if first_time and not items:
                    DEBUG_HTML.write_text(page.content(), encoding="utf-8")
                hits = 0
                for p in items:
                    if p["id"] in seen:
                        continue
                    seen.add(p["id"])
                    if first_time:
                        continue
                    if matches(cfg, p):
                        send_telegram(cfg, format_msg(p))
                        hits += 1
                        time.sleep(1)
                save_seen(seen)
                print(f"[{time.strftime('%H:%M:%S')}] на странице {len(items)}, новых подходящих {hits}")
                first_time = False
            except Exception as e:
                print(f"[err] {e}")
            remain = end - time.time()
            if remain <= 5:
                break
            time.sleep(min(interval, int(remain)))
        browser.close()


if __name__ == "__main__":
    try:
        if "--loop-for" in sys.argv:
            i = sys.argv.index("--loop-for")
            secs = int(sys.argv[i + 1]) if i + 1 < len(sys.argv) else 240
            run_for(secs)
        elif "--once" in sys.argv:
            run_once()
        else:
            run()
    except KeyboardInterrupt:
        print("\nОстановлено.")
