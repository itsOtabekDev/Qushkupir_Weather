import asyncio
import json
import logging
import os
import re
import time
from functools import lru_cache
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from telegram import Message, ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters


LOGGER = logging.getLogger(__name__)
DEFAULT_CITY = "Кушкупир"

WEATHER_BUTTON = "Погода в Кушкупире"
CITY_BUTTON = "Выбрать город"
REFRESH_BUTTON = "Обновить погоду"
FORECAST_BUTTON = "Прогноз на 3 дня"
HELP_BUTTON = "Помощь / меню"

WEATHER = {
    0: "Ясно",
    1: "Преимущественно ясно",
    2: "Переменная облачность",
    3: "Облачно",
    45: "Туман",
    48: "Изморозь",
    51: "Небольшая морось",
    61: "Небольшой дождь",
    63: "Умеренный дождь",
    65: "Сильный дождь",
    71: "Небольшой снег",
    73: "Умеренный снег",
    75: "Сильный снег",
    95: "Гроза",
}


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


@lru_cache(maxsize=128)
def get_place(city: str) -> dict[str, Any] | None:
    normalized_city = city.casefold()
    for apostrophe in ("'", "ʻ", "ʼ", "’"):
        normalized_city = normalized_city.replace(apostrophe, "")
    normalized_city = "".join(character for character in normalized_city if character.isalnum())
    qoshkopir_aliases = ("кушкупир", "қўшкўпир", "qoshkopir", "qushkupir", "kushkupir")
    if any(alias in normalized_city for alias in qoshkopir_aliases):
        # Open-Meteo does not index Qoshkopir; use its OpenStreetMap town-center coordinates.
        return {
            "name": "Кушкупир",
            "latitude": 41.533715,
            "longitude": 60.351907,
        }

    geo_url = "https://geocoding-api.open-meteo.com/v1/search?" + urlencode({
        "name": city,
        "count": 1,
        "language": "ru",
        "format": "json",
    })
    with urlopen(geo_url, timeout=10) as response:
        places = json.load(response).get("results", [])
    return places[0] if places else None


def get_weather(city: str) -> str:
    return _get_weather(city, int(time.time() // 600))


@lru_cache(maxsize=128)
def _get_weather(city: str, _cache_bucket: int) -> str:
    place = get_place(city)
    if not place:
        return f"Не нашёл город «{city}». Проверьте название."

    weather_url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m,weather_code",
        "timezone": "auto",
    })
    with urlopen(weather_url, timeout=10) as response:
        current = json.load(response)["current"]

    description = WEATHER.get(current["weather_code"], "Погодные условия")
    return (
        f"Погода в {place['name']}:\n"
        f"{description}\n"
        f"Температура: {current['temperature_2m']}°C "
        f"(ощущается как {current['apparent_temperature']}°C)\n"
        f"Влажность: {current['relative_humidity_2m']}%\n"
        f"Ветер: {current['wind_speed_10m']} км/ч"
    )


def get_forecast(city: str) -> str:
    return _get_forecast(city, int(time.time() // 1800))


@lru_cache(maxsize=128)
def _get_forecast(city: str, _cache_bucket: int) -> str:
    place = get_place(city)
    if not place:
        return f"Не нашёл город «{city}». Проверьте название."

    forecast_url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": 3,
        "timezone": "auto",
    })
    with urlopen(forecast_url, timeout=10) as response:
        daily = json.load(response)["daily"]

    lines = [f"Прогноз на 3 дня для {place['name']}:"]
    precipitation = daily.get("precipitation_probability_max", [None] * len(daily["time"]))
    for day, low, high, code, rain_chance in zip(
        daily["time"],
        daily["temperature_2m_min"],
        daily["temperature_2m_max"],
        daily["weather_code"],
        precipitation,
    ):
        description = WEATHER.get(code, "Погодные условия")
        rain_text = f", осадки: {rain_chance}%" if rain_chance is not None else ""
        lines.append(f"{day}: {description}, {low}–{high}°C{rain_text}")
    return "\n".join(lines)


async def send_weather(message: Message, city: str) -> None:
    try:
        result = await asyncio.to_thread(get_weather, city)
    except HTTPError as error:
        if error.code == 429:
            LOGGER.warning("Weather API rate limit reached for city %s", city)
            result = "Сервис погоды временно ограничил запросы. Подождите немного и попробуйте снова."
        else:
            LOGGER.exception("Не удалось получить погоду для города %s", city)
            result = "Не удалось получить погоду. Попробуйте позже."
    except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError):
        LOGGER.exception("Не удалось получить погоду для города %s", city)
        result = "Не удалось получить погоду. Попробуйте позже."
    await message.reply_text(result, reply_markup=main_keyboard())


async def send_forecast(message: Message, city: str) -> None:
    try:
        result = await asyncio.to_thread(get_forecast, city)
    except HTTPError as error:
        if error.code == 429:
            LOGGER.warning("Weather API rate limit reached for city %s", city)
            result = "Сервис погоды временно ограничил запросы. Подождите немного и попробуйте снова."
        else:
            LOGGER.exception("Не удалось получить прогноз для города %s", city)
            result = "Не удалось получить прогноз. Попробуйте позже."
    except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError):
        LOGGER.exception("Не удалось получить прогноз для города %s", city)
        result = "Не удалось получить прогноз. Попробуйте позже."
    await message.reply_text(result, reply_markup=main_keyboard())


def help_text() -> str:
    return (
        "Выберите действие на клавиатуре:\n"
        "• Погода в Кушкупире — текущая погода\n"
        "• Выбрать город — задать город для прогноза\n"
        "• Обновить погоду — повторно запросить текущую погоду\n"
        "• Прогноз на 3 дня — прогноз для выбранного города\n\n"
        "Также можно отправить команду /weather Ташкент.\n"
        "Координаты Кушкупира: © OpenStreetMap contributors."
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.setdefault("city", DEFAULT_CITY)
    context.user_data["awaiting_city"] = False
    await update.message.reply_text(
        "Привет! Я бот прогноза погоды. Выберите действие:",
        reply_markup=main_keyboard(),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(help_text(), reply_markup=main_keyboard())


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
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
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
