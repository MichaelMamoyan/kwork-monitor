# Kwork Monitor

Следит за лентой заказов Kwork и присылает новые подходящие заказы в Telegram,
чтобы откликаться первым. Работает под твоей залогиненной сессией (Playwright),
поэтому видит ленту так же, как ты в браузере.

Два файла:
- **login.py** — запускаешь ОДИН раз на маке, логинишься руками, сохраняется сессия.
- **monitor.py** — крутится постоянно (на сервере, чтобы работало при выключенном маке).

---

## 0. Telegram-бот (1 минута)

1. Напиши [@BotFather](https://t.me/BotFather) → `/newbot` → получи **токен**.
2. Напиши [@userinfobot](https://t.me/userinfobot) → он пришлёт твой **chat_id**.
3. Впиши оба в `config.json` → секция `telegram`.
4. Нажми `/start` своему новому боту (иначе он не сможет тебе писать).

---

## 1. Логин на маке (один раз)

```bash
cd ~/Developer/kwork-monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 -m playwright install chromium
python3 login.py
```

Откроется браузер → залогинься на Kwork → вернись в терминал, нажми Enter.
Появится файл `kwork_auth.json` — это твоя сессия.

Проверить, что всё работает, можно прямо на маке:
```bash
python3 monitor.py
```
Первый прогон молча запоминает текущую ленту (чтобы не прислать сразу всё).
Со второго — присылает только новые подходящие заказы. Ctrl+C для выхода.

> Если в консоли написало `карточки не найдены` и появился `debug_projects.html` —
> пришли этот файл разработчику, подкрутим извлечение под текущую вёрстку Kwork.

---

## 2. Сервер (чтобы работало при выключенном маке)

Нужен всегда включённый VPS. Подойдёт самый дешёвый дроплет DigitalOcean
(~$6/мес, у тебя уже есть аккаунт). Ubuntu 22.04+.

На сервере:
```bash
# зависимости для headless-браузера
sudo apt update && sudo apt install -y python3-venv
cd ~ && git clone <или просто скопируй папку kwork-monitor>
cd kwork-monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 -m playwright install --with-deps chromium
```

Перенеси на сервер **config.json** и **kwork_auth.json** (например через `scp`):
```bash
scp config.json kwork_auth.json user@IP:~/kwork-monitor/
```

Запусти как службу, чтобы работало 24/7 и само поднималось после перезагрузки:
```bash
# создать юнит systemd
sudo tee /etc/systemd/system/kwork-monitor.service >/dev/null <<EOF
[Unit]
Description=Kwork Monitor
After=network.target

[Service]
WorkingDirectory=/root/kwork-monitor
ExecStart=/root/kwork-monitor/.venv/bin/python3 monitor.py
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now kwork-monitor
sudo systemctl status kwork-monitor      # проверить
journalctl -u kwork-monitor -f           # смотреть логи
```

---

## Когда сессия протухнет

Монитор пришлёт: ⚠️ «Kwork: сессия протухла».
Тогда на маке снова `python3 login.py`, и перезалей свежий `kwork_auth.json` на сервер:
```bash
scp kwork_auth.json user@IP:~/kwork-monitor/
sudo systemctl restart kwork-monitor
```

---

## Настройка фильтра

Всё в `config.json`, код трогать не нужно:
- `include` — слова, по которым заказ подходит (хватает одного совпадения).
- `exclude` — слова-стопы (спам, серые схемы) — такой заказ отбрасывается.
- `min_budget` — не слать дешевле этой суммы (0 = слать все).
- `poll_interval_sec` — как часто проверять (90 с по умолчанию).

После правки `config.json` на сервере: `sudo systemctl restart kwork-monitor`.

---

## Безопасность

`kwork_auth.json` — это твоя сессия Kwork (фактически ключ от аккаунта).
Он в `.gitignore`, не коммить его и никому не показывай. Если засветил —
разлогинься на Kwork и сделай `login.py` заново, старый файл станет недействителен.
