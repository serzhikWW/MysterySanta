# 🎅 Тайный Санта

Веб-приложение для обмена подарками: Flask + SQLite (без ORM), Jinja2, CSS и JavaScript.
В локальной версии обновлены экраны, добавлены просмотр приглашения до входа, копирование ссылки и раскрытие результата в конверте. Доступны две темы, наклон иллюстрации за курсором и раскрытие бумажной карточки после жеребьёвки. После входа и регистрации появляется короткий салют. Шрифты и иллюстрации хранятся в `static/`. Бюджет у новых групп задаётся целой суммой в рублях.

Исходный проект — [serzhikWW/MysterySanta](https://github.com/serzhikWW/MysterySanta/tree/be9d2a90752f2c9d6539a5e15fd0aee934d96074). Для локального запуска создаётся новая SQLite-база.

## Возможности

- Регистрация/вход (пароли — `werkzeug.security`), CSRF на всех POST (Flask-WTF).
- Группы с бюджетом, датой обмена и ссылкой-приглашением.
- Пожелания участников, исключения пар (действуют в обе стороны).
- Жеребьёвка одним циклом (`random.SystemRandom`) — никто не дарит себе, нет замкнутых пар
  в группах от 4 человек; до 1000 попыток обойти исключения; запись в одной транзакции.
- Анонимные чаты «Санта ⇄ подопечный». id Санты никогда не попадает в HTML/URL;
  у организатора нет доступа к парам.

## Структура

```
app.py             — всё приложение
schema.sql         — схема БД (применяется при старте, IF NOT EXISTS)
templates/         — Jinja2-шаблоны
static/style.css   — оформление и адаптивная вёрстка
static/interface.js — копирование приглашения, прокрутка чата и анимация приветствия
static/theme.js   — переключатель темы и сохранение выбора в браузере
static/countdown.js
requirements.txt
Dockerfile, docker-compose.yml, Caddyfile, .env.example — деплой в Docker
```

База `santa.db` создаётся рядом с `app.py` при первом запуске.

## Переменные окружения

| Переменная              | Назначение                                          | По умолчанию                |
|-------------------------|-----------------------------------------------------|-----------------------------|
| `SECRET_KEY`            | ключ подписи сессий и CSRF — **обязательно в проде** | dev-ключ (небезопасен)      |
| `DATABASE_PATH`         | путь к файлу SQLite                                  | `./santa.db`                |
| `SESSION_COOKIE_SECURE` | `1` — cookie только по HTTPS                          | выключено                   |
| `TRUST_PROXY`           | `1` — доверять X-Forwarded-* от одного reverse proxy | выключено                   |

Сгенерировать ключ:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

## Запуск локально

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SECRET_KEY = "любая-длинная-строка"
flask --app app run --debug
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export SECRET_KEY="любая-длинная-строка"
flask --app app run --debug
```

Откройте http://127.0.0.1:5000. Чтобы проверить игру, зарегистрируйте трёх пользователей
(например, в обычном окне, в приватном окне и в другом браузере), создайте группу и
отправьте остальным ссылку-приглашение.

## Деплой на VPS в Docker

Схема: контейнер `web` (gunicorn + Flask) и контейнер `caddy` (reverse proxy,
автоматический HTTPS от Let's Encrypt). База SQLite лежит в именованном volume
`santa-data` и переживает пересборку контейнеров.

1. **Подготовка сервера** (Ubuntu/Debian): установите Docker по официальной инструкции
   https://docs.docker.com/engine/install/ — вместе с ним ставится `docker compose`.
   Откройте порты 80 и 443 (например, `ufw allow 80,443/tcp`).

2. **Домен.** Создайте A-запись (например, `santa.example.com`) на IP сервера.
   Она должна заработать до первого запуска — иначе Caddy не получит сертификат.

3. **Код и настройки:**
   ```bash
   git clone https://github.com/<you>/MysterySanta.git && cd MysterySanta
   cp .env.example .env
   python3 -c "import secrets; print(secrets.token_hex(32))"   # вставьте в SECRET_KEY
   nano .env                                                   # SECRET_KEY и DOMAIN
   ```

4. **Запуск:**
   ```bash
   docker compose up -d --build
   docker compose ps          # web должен быть healthy
   docker compose logs -f     # логи (Ctrl+C — выйти)
   ```
   Откройте `https://santa.example.com`.

**Обновление:**
```bash
git pull && docker compose up -d --build
```

**Бэкап базы** (можно повесить на cron):
```bash
docker compose exec web python -c "import sqlite3; s=sqlite3.connect('/data/santa.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d); d.close()"
docker compose cp web:/data/backup.db ./santa-$(date +%F).db
```

**Восстановление:** `docker compose cp ./santa-2026-12-01.db web:/data/santa.db && docker compose restart web`.

**Локальная проверка Docker-сборки:** оставьте в `.env` `DOMAIN=localhost`, запустите
`docker compose up -d --build` и откройте https://localhost. Caddy выпустит
самоподписанный сертификат, браузер предупредит — это нормально.

> ⚠️ `docker compose down -v` удаляет volumes, то есть **базу и сертификаты**.
> Для остановки используйте `docker compose down` без `-v`.

## Деплой на PythonAnywhere (бесплатный аккаунт)

1. **Регистрация.** Создайте аккаунт на https://www.pythonanywhere.com.
   Далее `USERNAME` — ваш логин там.

2. **Загрузка кода.** Откройте вкладку **Consoles → Bash** и выполните одно из двух:
   - из git-репозитория:
     ```bash
     git clone https://github.com/<you>/MysterySanta.git ~/MysterySanta
     ```
   - или загрузите zip-архив через вкладку **Files** и распакуйте:
     ```bash
     cd ~ && unzip MysterySanta.zip -d MysterySanta
     ```
   Папку `.venv` и файл `santa.db` загружать не нужно.

3. **Виртуальное окружение** (там же, в Bash-консоли):
   ```bash
   cd ~/MysterySanta
   python3.12 -m venv ~/.virtualenvs/santa
   source ~/.virtualenvs/santa/bin/activate
   pip install -r requirements.txt
   ```

4. **Секретный ключ.** Сгенерируйте и скопируйте:
   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

5. **Создание веб-приложения.** Вкладка **Web → Add a new web app → Next →
   Manual configuration** (не «Flask»!) → **Python 3.12** → Next.

6. **Virtualenv.** На вкладке **Web**, в разделе *Virtualenv*, укажите:
   `/home/USERNAME/.virtualenvs/santa`

7. **WSGI-файл.** В разделе *Code* нажмите ссылку на
   `/var/www/USERNAME_pythonanywhere_com_wsgi.py`, удалите всё содержимое и вставьте:
   ```python
   import os
   import sys

   project = "/home/USERNAME/MysterySanta"
   if project not in sys.path:
       sys.path.insert(0, project)

   os.environ["SECRET_KEY"] = "вставьте-сгенерированный-ключ"
   os.environ["SESSION_COOKIE_SECURE"] = "1"
   # os.environ["DATABASE_PATH"] = "/home/USERNAME/MysterySanta/santa.db"

   from app import app as application
   ```
   Сохраните (**Save**).

8. **Статика.** В разделе *Static files* добавьте:
   - URL: `/static/`
   - Directory: `/home/USERNAME/MysterySanta/static`

9. **HTTPS.** В разделе *Security* включите **Force HTTPS**.

10. **Запуск.** Нажмите зелёную кнопку **Reload USERNAME.pythonanywhere.com** и откройте
    `https://USERNAME.pythonanywhere.com`. База создастся автоматически при первом запросе.

11. **Если что-то не работает** — смотрите *Log files → Error log* на вкладке **Web**.

### Обновление кода

```bash
cd ~/MysterySanta && git pull
source ~/.virtualenvs/santa/bin/activate && pip install -r requirements.txt
```
Затем **Web → Reload**. Схема применяется через `IF NOT EXISTS`, данные не теряются.

### Бэкап базы

```bash
cp ~/MysterySanta/santa.db ~/santa-$(date +%F).db
```

> На бесплатном тарифе веб-приложение нужно продлевать раз в 3 месяца кнопкой
> «Run until 3 months from today» на вкладке **Web**.
