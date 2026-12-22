# Погодный бот Qushkupir

Telegram-бот показывает текущую погоду и прогноз на 3 дня через WeatherAPI.

## Установка

Создайте виртуальное окружение и установите зависимости:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Для PyCharm выберите `.venv` как интерпретатор проекта и задайте `TELEGRAM_BOT_TOKEN` и `WEATHER_API_KEY` в переменных окружения конфигурации запуска `main.py`. Не сохраняйте секреты в исходниках и не публикуйте конфигурацию с ними.

## Бесплатный запуск на Render

В репозитории есть `render.yaml`. В Render выберите **New → Blueprint**, подключите этот GitHub-репозиторий и создайте Blueprint на плане Free. При настройке добавьте:

- `TELEGRAM_BOT_TOKEN` — токен бота из BotFather.
- `WEATHER_API_KEY` — ключ бесплатного плана [WeatherAPI](https://www.weatherapi.com/signup).
- `TELEGRAM_WEBHOOK_SECRET` — создайте локально командой `python -c "import secrets; print(secrets.token_hex(32))"`.

В Render бот работает через webhook, а при локальном запуске — через polling. Бесплатный Render Web Service засыпает после 15 минут без входящих запросов; первое сообщение после сна может обрабатываться с задержкой.

## Запуск и проверка

Запустите `main.py`, затем отправьте боту `/start`. Клавиатура предлагает погоду в Кушкупире, выбор города, обновление, прогноз и помощь. После выбора города обновление и прогноз используют сохранённый город.

Текущая погода кэшируется на 10 минут, прогноз — на 30 минут.

Запустить тесты:

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```
