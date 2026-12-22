import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from functools import lru_cache
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from telegram import Message, ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

import subscriber_store


LOGGER = logging.getLogger(__name__)
DEFAULT_CITY = "Кушкупир"

WEATHER_BUTTON = "Погода в Кушкупире"
CITY_BUTTON = "Выбрать город"
REFRESH_BUTTON = "Обновить погоду"
FORECAST_BUTTON = "Прогноз на 3 дня"
HELP_BUTTON = "Помощь / меню"


class WeatherAPIError(Exception):
    def __init__(self, http_status: int | None, api_code: int | None) -> None:
        self.http_status = http_status
        self.api_code = api_code


def main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [WEATHER_BUTTON, CITY_BUTTON],
            [REFRESH_BUTTON, FORECAST_BUTTON],
            [HELP_BUTTON],
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
    )


def location_query(city: str) -> str:
    normalized_city = city.casefold()
    for apostrophe in ("'", "ʻ", "ʼ", "’"):
        normalized_city = normalized_city.replace(apostrophe, "")
    normalized_city = "".join(character for character in normalized_city if character.isalnum())
    qoshkopir_aliases = ("кушкупир", "қўшкўпир", "qoshkopir", "qushkupir", "kushkupir")
    if any(alias in normalized_city for alias in qoshkopir_aliases):
        return "41.533715,60.351907"
    return city.strip()


def location_display_name(city: str, api_name: str) -> str:
    if location_query(city) == "41.533715,60.351907":
        return "Кушкупир"
    return api_name


def request_weather_api(endpoint: str, city: str) -> dict:
    key = os.environ.get("WEATHER_API_KEY")
    if not key:
        raise WeatherAPIError(None, 1002)

    query_parameters = {
        "key": key,
        "q": location_query(city),
        "lang": "ru",
    }
    if endpoint == "forecast":
        query_parameters["days"] = "3"
    url = f"https://api.weatherapi.com/v1/{endpoint}.json?{urlencode(query_parameters)}"
    try:
        with urlopen(url, timeout=10) as response:
            data = json.load(response)
    except HTTPError as error:
        try:
            error_data = json.loads(error.read().decode("utf-8")).get("error", {})
            api_code = error_data.get("code")
        except (AttributeError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            api_code = None
        raise WeatherAPIError(error.code, api_code) from None
    if "error" in data:
        raise WeatherAPIError(None, data["error"].get("code"))
    return data


def get_weather(city: str) -> str:
    return _get_weather(city, int(time.time() // 600))


@lru_cache(maxsize=128)
def _get_weather(city: str, _cache_bucket: int) -> str:
    data = request_weather_api("current", city)
    location_data = data["location"]
    location = location_display_name(city, location_data["name"])
    local_time = datetime.fromisoformat(location_data["localtime"])
    current = data["current"]
    return (
        f"🌦 Погода в {location}\n"
        f"📅 {local_time:%d.%m.%Y} · {local_time:%H:%M} (местное время)\n\n"
        f"☁️ {current['condition']['text']}\n\n"
        f"🌡 Температура: {current['temp_c']} °C\n"
        f"🤗 Ощущается как: {current['feelslike_c']} °C\n"
        f"💧 Влажность: {current['humidity']}%\n"
        f"💨 Ветер: {current['wind_kph']} км/ч"
    )


def get_forecast(city: str) -> str:
    return _get_forecast(city, int(time.time() // 1800))


@lru_cache(maxsize=128)
def _get_forecast(city: str, _cache_bucket: int) -> str:
    data = request_weather_api("forecast", city)
    location = location_display_name(city, data["location"]["name"])
    forecast_days = data["forecast"]["forecastday"]
    lines = [f"📅 Прогноз на 3 дня · {location}"]
    for forecast_day in forecast_days:
        day = forecast_day["day"]
        date = datetime.strptime(forecast_day["date"], "%Y-%m-%d").strftime("%d.%m.%Y")
        lines.append(
            f"\n📆 {date}\n"
            f"  ☁️ {day['condition']['text']}\n"
            f"  🌡 {day['mintemp_c']}–{day['maxtemp_c']} °C · "
            f"💧 Осадки: {day['daily_chance_of_rain']}%"
        )
    return "\n".join(lines)


async def send_weather(message: Message, city: str) -> None:
    try:
        result = await asyncio.to_thread(get_weather, city)
    except WeatherAPIError as error:
        LOGGER.warning(
            "WeatherAPI error status=%s code=%s city=%s",
            error.http_status,
            error.api_code,
            city,
        )
        result = weather_api_error_message(error, city)
    except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        LOGGER.warning("Weather request failed (%s) for city %s", type(error).__name__, city)
        result = "Не удалось получить погоду. Попробуйте позже."
    await message.reply_text(result, reply_markup=main_keyboard())


async def send_forecast(message: Message, city: str) -> None:
    try:
        result = await asyncio.to_thread(get_forecast, city)
    except WeatherAPIError as error:
        LOGGER.warning(
            "WeatherAPI error status=%s code=%s city=%s",
            error.http_status,
            error.api_code,
            city,
        )
        result = weather_api_error_message(error, city, forecast=True)
    except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        LOGGER.warning("Forecast request failed (%s) for city %s", type(error).__name__, city)
        result = "Не удалось получить прогноз. Попробуйте позже."
    await message.reply_text(result, reply_markup=main_keyboard())


def weather_api_error_message(error: WeatherAPIError, city: str, forecast: bool = False) -> str:
    if error.api_code == 1006:
        return f"Не нашёл город «{city}». Проверьте название."
    if error.http_status == 429 or error.api_code == 2007:
        return "Бесплатный лимит WeatherAPI исчерпан. Попробуйте позже."
    if error.api_code in (1002, 2006, 2008):
        return "Проверьте, что в настройках задан действующий WEATHER_API_KEY."
    if forecast:
        return "Не удалось получить прогноз. Попробуйте позже."
    return "Не удалось получить погоду. Попробуйте позже."


def help_text() -> str:
    return (
        "Выберите действие на клавиатуре:\n"
        "• Погода в Кушкупире — текущая погода\n"
        "• Выбрать город — задать город для прогноза\n"
        "• Обновить погоду — повторно запросить текущую погоду\n"
        "• Прогноз на 3 дня — прогноз для выбранного города\n\n"
        "Команды: /weather Ташкент — погода в другом городе, /stop — отключить рассылку.\n"
        "Координаты Кушкупира: © OpenStreetMap contributors."
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.setdefault("city", DEFAULT_CITY)
    context.user_data["awaiting_city"] = False
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if chat.type != "private":
        await message.reply_text("Отправьте /start в личном чате с ботом.")
        return
    if not await update_subscriber_store(
        message,
        subscriber_store.subscribe,
        chat.id,
        failure_message="Не удалось включить рассылку. Попробуйте отправить /start ещё раз.",
    ):
        return
    await message.reply_text(
        "Привет! Вы подписаны на погоду каждый день в 08:00 и 12:00 "
        "по времени Узбекистана. Для отмены отправьте /stop.",
        reply_markup=main_keyboard(),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(help_text(), reply_markup=main_keyboard())


async def stop_morning_weather(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if not await update_subscriber_store(
        message,
        subscriber_store.unsubscribe,
        chat.id,
        failure_message="Не удалось отменить рассылку. Попробуйте ещё раз позже.",
    ):
        return
    await message.reply_text(
        "Утренняя и дневная рассылка отключена. Чтобы включить её снова, отправьте /start.",
        reply_markup=main_keyboard(),
    )


async def update_subscriber_store(
    message: Message,
    operation: Callable[..., None],
    *args: object,
    failure_message: str,
) -> bool:
    try:
        await asyncio.to_thread(operation, *args)
    except (subscriber_store.SubscriberStoreError, json.JSONDecodeError, UnicodeDecodeError) as error:
        status = error.http_status if isinstance(error, subscriber_store.SubscriberStoreError) else None
        LOGGER.warning("Subscriber store request failed (status=%s)", status)
        await message.reply_text(failure_message, reply_markup=main_keyboard())
        return False
    return True


async def weather(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = " ".join(context.args).strip()
    if not city:
        await update.message.reply_text(
            "Напишите город, например: /weather Ташкент",
            reply_markup=main_keyboard(),
        )
        return

    context.user_data["city"] = city
    context.user_data["awaiting_city"] = False
    if update.effective_chat is not None:
        if update.message is not None:
            await update_subscriber_store(
                update.message,
                subscriber_store.update_city,
                update.effective_chat.id,
                city,
                failure_message="Не удалось обновить город для рассылки.",
            )
    await send_weather(update.message, city)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if message is None or not message.text:
        return

    text = message.text.strip()
    if text == CITY_BUTTON:
        context.user_data["awaiting_city"] = True
        await message.reply_text(
            "Отправьте название города, например: Ташкент.",
            reply_markup=main_keyboard(),
        )
        return

    awaiting_city = context.user_data.pop("awaiting_city", False)
    city = context.user_data.get("city", DEFAULT_CITY)
    if text == WEATHER_BUTTON:
        city = DEFAULT_CITY
        context.user_data["city"] = city
        await send_weather(message, city)
    elif text == REFRESH_BUTTON:
        await send_weather(message, city)
    elif text == FORECAST_BUTTON:
        await send_forecast(message, city)
    elif text == HELP_BUTTON:
        await message.reply_text(help_text(), reply_markup=main_keyboard())
    elif awaiting_city:
        selected_city = text
        context.user_data["city"] = selected_city
        if update.effective_chat is not None:
            await update_subscriber_store(
                message,
                subscriber_store.update_city,
                update.effective_chat.id,
                selected_city,
                failure_message="Не удалось обновить город для рассылки.",
            )
        await send_weather(message, selected_city)
    else:
        await message.reply_text(
            "Выберите действие на клавиатуре или отправьте /help.",
            reply_markup=main_keyboard(),
        )


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Переменная окружения TELEGRAM_BOT_TOKEN не задана.")
    if not os.environ.get("WEATHER_API_KEY"):
        raise SystemExit("Переменная окружения WEATHER_API_KEY не задана.")
    if not os.environ.get("SUPABASE_URL") or not os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        raise SystemExit("Задайте SUPABASE_URL и SUPABASE_SERVICE_ROLE_KEY.")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("stop", stop_morning_weather))
    app.add_handler(CommandHandler("weather", weather))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    render_url = os.environ.get("RENDER_EXTERNAL_URL")
    if not render_url:
        app.run_polling()
        return

    webhook_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET")
    if not webhook_secret or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", webhook_secret):
        raise SystemExit(
            "На Render задайте TELEGRAM_WEBHOOK_SECRET: 1–256 символов A–Z, a–z, 0–9, _ или -."
        )

    app.run_webhook(
        listen="0.0.0.0",
        port=int(os.environ.get("PORT", "10000")),
        url_path=webhook_secret,
        webhook_url=f"{render_url.rstrip('/')}/{webhook_secret}",
        secret_token=webhook_secret,
    )


if __name__ == "__main__":
    main()
