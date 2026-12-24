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

Для карты выбора ПВЗ задайте в `.env` браузерный ключ `YANDEX_MAPS_API_KEY` для JavaScript API из [кабинета разработчика Яндекса](https://developer.tech.yandex.ru/). Адреса ПВЗ предоставляет Photon. Без ключа адрес можно ввести вручную.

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

Контейнер `caddy` принимает HTTPS, `web` запускает Flask через Gunicorn,
`db` хранит PostgreSQL в томе `postgres-data`, `telegram` получает команды бота
и отправляет уведомления. Наружу публикуются только порты Caddy. Журналы каждого
контейнера ротируются по 10 МБ с хранением до трёх файлов.

1. На VPS с Debian 12 установите [Docker Engine и плагин Compose](https://docs.docker.com/engine/install/debian/).
   Для сайта откройте входящие порты `80/tcp` и `443/tcp`. В DNS направьте A-запись
   домена на публичный IPv4 VPS. Если есть AAAA-запись, она должна указывать на IPv6 этого VPS.
   [Настройка HTTPS в Caddy](https://caddyserver.com/docs/quick-starts/https)

2. Загрузите ветку `no_ads` на сервер. Если она опубликована в Git:
   ```bash
   git clone --single-branch --branch no_ads https://github.com/serzhikWW/MysterySanta.git
   cd MysterySanta
   ```
   Для локальной ветки можно передать подготовленный архив исходников на VPS и распаковать
   его командой `tar -xzf mysterysanta-no_ads.tar.gz`, затем перейти в каталог `MysterySanta`.
   На первом запуске создайте файл настроек:
   ```bash
   install -m 600 deploy/vps.env.example .env
   nano .env
   ```
   На первом запуске задайте `DOMAIN`, `PUBLIC_BASE_URL=https://ваш-домен`, новые `SECRET_KEY`
   и `POSTGRES_PASSWORD`, а также `TELEGRAM_BOT_TOKEN`. Готовые публичные реквизиты
   и правила хранения укажите в `LEGAL_*`. Файл `.env` с секретами остаётся на VPS.

3. Соберите образ и проверьте PostgreSQL, Flask и доступ к Telegram с VPS:
   ```bash
   docker compose build web
   docker compose up -d --wait db web
   docker compose --profile telegram run --rm --no-deps telegram flask --app app telegram-check
   ```
   При сбое прямого доступа можно повторить проверку с [ретранслятором](#cloudflare-worker).
   Если он используется, учтите этот маршрут данных в политике.

4. Когда документы готовы и DNS указывает на VPS, остановите прежний обработчик этого бота.
   На машине, где он сейчас работает, для Docker используйте `docker compose --profile telegram stop telegram`.
   Затем на VPS запустите весь стек и проверьте HTTPS и бота:
   ```bash
   docker compose --profile telegram up -d --wait
   docker compose --profile telegram ps
   docker compose --profile telegram logs --tail 30 caddy telegram
   curl -fsS https://ваш-домен/healthz
   ```
   На сайте проверьте получение кода через Telegram и включение уведомлений в профиле.

**Обновление Git-копии**
```bash
git pull --ff-only
docker compose build web
docker compose --profile telegram up -d --wait
```

**Бэкап базы** (Bash):
```bash
install -d -m 700 "$HOME/mystery-santa-backups"
umask 077
docker compose exec -T db pg_dump -U santa -Fc santa > "$HOME/mystery-santa-backups/santa.dump"
```

**Восстановление в пустую базу** перед запуском web:
```bash
docker compose exec -T db pg_restore --exit-on-error --single-transaction -U santa -d santa < "$HOME/mystery-santa-backups/santa.dump"
```

**Локальная проверка Docker-сборки:** оставьте в `.env` `DOMAIN=localhost`, запустите
`docker compose up -d --build` и откройте https://localhost. Caddy выпустит
самоподписанный сертификат, браузер предупредит — это нормально.

> ⚠️ `docker compose down -v` удаляет volumes, то есть **базу и сертификаты**.
> Для остановки используйте `docker compose --profile telegram down` без `-v`.

По окончании игры остановите стек и проверьте, где остались данные. Удалите
данные аккаунтов и игр в течение 30 дней после закрытия сервиса.
Учитывайте том PostgreSQL, ручные дампы, журналы и снимки у провайдера. Срок и способ
удаления копий VPS нужно подтвердить в кабинете или у поддержки провайдера.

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

## Почта Санты в Telegram

Создайте бота через [@BotFather](https://t.me/BotFather). Название **Почта Санты**.
Предлагаемое имя пользователя — `PochtaSantyBot`, если доступно. Для фото
бота используйте `static/santa-post-bot.png`.

В BotFather можно сразу заполнить карточку бота:

- Описание для первого экрана (`/setdescription`) — «🎄 Здесь живёт Почта Санты.
  Подключи бота в профиле Тайного Санты, и я сообщу, когда откроется твой
  конверт или в анонимном чате появится новое сообщение».
- Короткое описание (`/setabouttext`) — «🎁 Доставляю новости о жеребьёвке
  и новых сообщениях в Тайном Санте».
- Обложка до нажатия «Старт» (Edit Description Picture) —
  `static/santa-post-welcome.jpg`.

На обычный `/start` бот автоматически показывает эту же ёлку с приветствием
и кнопкой на сайт. При входе по ссылке привязки бот сразу присылает код.

В существующем `.env` для подключения бота достаточно добавить
`TELEGRAM_BOT_TOKEN`. Имя определяется через Telegram Bot API.
`TELEGRAM_BOT_USERNAME` можно задать явно для дополнительной проверки.
`PUBLIC_BASE_URL` — публичный HTTPS-адрес сайта. Он нужен для кнопок в уведомлениях
и загрузки обложки приветствия. Не добавляйте `.env` в Git.

Если на VPS нужен HTTP-прокси с CONNECT, заполните `TELEGRAM_PROXY`
например `http://proxy.example.internal:3128`. Прокси применяется только к
Telegram Bot API. На сервере с уже настроенным `HTTPS_PROXY` он используется
как запасная настройка. Уберите `api.telegram.org` из `NO_PROXY`, если он там есть.

```bash
docker compose build web
docker compose --profile telegram up -d --wait
docker compose logs -f telegram
```

Одноразовая диагностика через ту же сеть контейнера:

```bash
docker compose exec telegram flask --app app telegram-check
```

Она проверяет токен, доступ к API и наличие webhook. Входящие команды и
исходящая очередь работают независимо. Очередь проверяется каждую секунду
в простое. При временном сбое отправка повторяется с увеличивающейся паузой
и учитывает `retry_after` от Telegram.

### Cloudflare Worker

1. В Workers & Pages создайте Hello World Worker, например `santa-telegram`.
   В редакторе Worker замените пример содержимым `cloudflare/telegram-relay.mjs`.
2. В Settings → Variables and Secrets добавьте тип **Secret**:
   `TELEGRAM_BOT_TOKEN` (токен из BotFather) и `TELEGRAM_RELAY_SECRET`
   (сгенерируйте `openssl rand -hex 32`). Опубликуйте Worker.
3. На VPS задайте `TELEGRAM_RELAY_URL=https://<имя>.<поддомен>.workers.dev`,
   `TELEGRAM_BOT_USERNAME=PochtaSantyBot` и тот же `TELEGRAM_RELAY_SECRET`
   в `.env`. Токен Telegram в режиме Worker хранится в Cloudflare.
4. Перезапустите Compose с профилем `telegram` и запустите `telegram-check`
   из контейнера. Проверьте тестовую привязку с сайта и уведомление.

В профиле участник открывает отдельную страницу подключения, переходит к боту по одноразовой ссылке, нажимает
«Старт» и вводит код из личного чата на сайте. Ссылка и код действуют до
10 минут. Чат и жеребьёвка остаются на сайте. Бот отправляет только
выбранные уведомления со ссылкой в нужную игру или диалог.

При регистрации обязательны имя, логин, пароль, подтверждение Telegram,
согласие на обработку данных и отметка об ознакомлении с политикой.
Войти можно с логином и паролем или одноразовым кодом в привязанном Telegram.
Сессия сохраняется на три дня. В существующем аккаунте Telegram можно привязать в профиле.

Запускайте один процесс `telegram-worker` на токен. Он получает обновления
через long polling, поэтому отдельный публичный адрес для бота не нужен.

## Автоматический деплой на VPS

GitHub Actions проверяет пул-реквесты в `main` и коммиты в этой ветке. Таймер
`mysterysanta-deploy.timer` на VPS сверяет текущий коммит `main` примерно раз
в две минуты и разворачивает его после успешного CI. Выпуски хранятся в
`/var/lib/mysterysanta-deploy/releases`, а ссылка `current` указывает на активный.
Сервисы продолжают использовать Compose-проект `mysterysanta` и настройки из
`/opt/mysterysanta/.env`. Если после запуска проверка здоровья не проходит,
скрипт восстанавливает предыдущий выпуск.

Для собственного домена укажите его в `DOMAIN` и задайте
`PUBLIC_BASE_URL=https://имя-домена`. В `DOMAIN_ALIASES` можно перечислить
через пробел дополнительные имена для перенаправления на основной домен.
Все указанные имена должны вести на этот VPS.

Установите службу и таймер из проверенной копии `main` на VPS:

```bash
sudo install -m 0755 deploy/update-vps.sh /usr/local/sbin/mysterysanta-deploy
sudo install -m 0644 deploy/mysterysanta-deploy.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mysterysanta-deploy.timer
```

Журнал деплоя доступен через `journalctl -u mysterysanta-deploy.service`. Для
повтора выпуска после устранения причины сбоя удалите файл `failed` в
`/var/lib/mysterysanta-deploy` и запустите службу вручную.

## Документы для публичного запуска

На регистрации доступны политика обработки персональных данных и отдельное согласие
на обработку. Уведомления о жеребьёвке и новых сообщениях можно включить на регистрации
или настроить в профиле.

Заполните переменные `LEGAL_*` в `.env` по [шаблону для VPS](deploy/vps.env.example).
Сверьте реквизиты оператора, сроки хранения и удаления резервных копий,
место размещения базы и условия передачи данных Telegram и картографическим
поставщикам. При любых пустых полях страницы отмечены как проекты. При утверждении
новой редакции документов обновите `LEGAL_VERSION` в `app.py`.
