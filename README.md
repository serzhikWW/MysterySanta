# 🎅 Тайный Санта

Веб-приложение для обмена подарками: Flask + PostgreSQL (без ORM), Jinja2, CSS и JavaScript.
На экране «Мои игры» можно создать игру или присоединиться по ссылке организатора. Та же ссылка открывается напрямую из чата. Приглашённый видит открытку с датой обмена и бюджетом, входит или регистрируется и подтверждает участие. После жеребьёвки участник открывает конверт с именем получателя, читает его пожелания и может написать в анонимный чат.

Исходный проект — [serzhikWW/MysterySanta](https://github.com/serzhikWW/MysterySanta/tree/be9d2a90752f2c9d6539a5e15fd0aee934d96074).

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

Таблицы создаются при запуске. Для локальной установки создайте базу командой
`createdb santa` под ролью PostgreSQL, которой будет пользоваться приложение.
В Docker Compose база и роль создаются автоматически.

## Переменные окружения

| Переменная              | Назначение                                          | По умолчанию                |
|-------------------------|-----------------------------------------------------|-----------------------------|
| `SECRET_KEY`            | ключ подписи сессий и CSRF — **обязательно в проде** | dev-ключ (небезопасен)      |
| `DATABASE_URL` | строка подключения PostgreSQL | `dbname=santa`, остальные параметры берутся из окружения libpq |
| `POSTGRES_PASSWORD` | пароль роли `santa` в Docker Compose | обязателен для Compose |
| `SESSION_COOKIE_SECURE` | `1` — cookie только по HTTPS                          | выключено                   |
| `TRUST_PROXY`           | `1` — доверять X-Forwarded-* от одного reverse proxy | выключено                   |

Сгенерировать ключ:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Для Яндекс Карт задайте в `.env` браузерный ключ `YANDEX_MAPS_API_KEY` из [кабинета разработчика Яндекса](https://developer.tech.yandex.ru/) для JavaScript API и перезапустите приложение. При запуске через Docker примените конфигурацию командой `docker compose up -d --build web`. Без ключа используется OpenStreetMap. Адреса ПВЗ в обоих режимах предоставляет Photon.

## Запуск локально

В примерах замените `USER` и `PASSWORD` реквизитами своей роли PostgreSQL.

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DATABASE_URL = "postgresql://USER:PASSWORD@localhost:5432/santa"
$env:SECRET_KEY = "любая-длинная-строка"
flask --app app run --debug
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL="postgresql://USER:PASSWORD@localhost:5432/santa"
export SECRET_KEY="любая-длинная-строка"
flask --app app run --debug
```

Откройте http://127.0.0.1:5000. Чтобы проверить игру, зарегистрируйте трёх пользователей
(например, в обычном окне, в приватном окне и в другом браузере), создайте группу и
отправьте остальным ссылку-приглашение.

## Деплой на VPS в Docker

Контейнер `caddy` принимает HTTPS, `web` запускает Flask через gunicorn, а `db` хранит PostgreSQL в томе `postgres-data`.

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
   nano .env                                                   # SECRET_KEY, POSTGRES_PASSWORD и DOMAIN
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

**Бэкап базы** (Bash):
```bash
docker compose exec -T db pg_dump -U santa -Fc santa > santa.dump
```

**Восстановление в пустую базу** перед запуском web:
```bash
docker compose exec -T db pg_restore --exit-on-error --single-transaction -U santa -d santa < santa.dump
```

**Локальная проверка Docker-сборки:** оставьте в `.env` `DOMAIN=localhost`, запустите
`docker compose up -d --build` и откройте https://localhost. Caddy выпустит
самоподписанный сертификат, браузер предупредит — это нормально.

> ⚠️ `docker compose down -v` удаляет volumes, то есть **базу и сертификаты**.
> Для остановки используйте `docker compose down` без `-v`.

## Перенос существующей SQLite-базы

Остановите старое приложение, чтобы за время переноса не появились новые записи.
При прямом запуске приложение и скрипт читают `.env` рядом с `app.py`.
Задайте в нём `POSTGRES_PASSWORD` для локальной роли `santa` и базы `santa` на
`127.0.0.1` либо укажите `DATABASE_URL` для другого подключения.
Выполните `python migrate_sqlite.py santa.db`
до первого входа в приложение. Команда читает SQLite и переносит все шесть таблиц
одной транзакцией. Целевая база должна быть пустой.

При обновлении старого Docker Compose сначала остановите контейнеры командой
`docker compose down` и добавьте `POSTGRES_PASSWORD` в `.env`. В каталоге того же
Compose-проекта выполните следующие команды (Bash). Подставьте имя прежнего тома
вместо `PROJECT_santa-data` из вывода `docker volume ls`.

```bash
docker compose build web
docker compose up -d --wait db
docker compose run --rm -v PROJECT_santa-data:/legacy:ro web python migrate_sqlite.py /legacy/santa.db
docker compose up -d
```

## Деплой на PythonAnywhere

Для этого варианта требуется доступная из веб-приложения база PostgreSQL.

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
   os.environ["DATABASE_URL"] = "postgresql://USER:PASSWORD@HOST:5432/santa"

   from app import app as application
   ```
   Сохраните (**Save**).

8. **Статика.** В разделе *Static files* добавьте:
   - URL: `/static/`
   - Directory: `/home/USERNAME/MysterySanta/static`

9. **HTTPS.** В разделе *Security* включите **Force HTTPS**.

10. **Запуск.** Нажмите зелёную кнопку **Reload USERNAME.pythonanywhere.com** и откройте
    `https://USERNAME.pythonanywhere.com`. Приложение создаст таблицы при старте.

11. **Если что-то не работает** — смотрите *Log files → Error log* на вкладке **Web**.

### Обновление кода

```bash
cd ~/MysterySanta && git pull
source ~/.virtualenvs/santa/bin/activate && pip install -r requirements.txt
```
Затем **Web → Reload**. Схема применяется через `IF NOT EXISTS`, данные не теряются.

### Бэкап базы

Задайте в консоли тот же `DATABASE_URL`, что и в WSGI.

```bash
pg_dump -Fc --dbname="$DATABASE_URL" --file="santa-$(date +%F).dump"
```

> На бесплатном тарифе веб-приложение нужно продлевать раз в 3 месяца кнопкой
> «Run until 3 months from today» на вкладке **Web**.
