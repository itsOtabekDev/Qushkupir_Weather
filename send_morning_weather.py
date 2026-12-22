import asyncio
import json
import logging
import os
from urllib.error import URLError

from telegram import Bot
from telegram.error import TelegramError

from main import WeatherAPIError, get_weather, weather_api_error_message
from subscriber_store import SubscriberStoreError, list_subscribers


LOGGER = logging.getLogger(__name__)


async def send_morning_message(bot: Bot, chat_id: int, city: str) -> bool:
    try:
        weather = await asyncio.to_thread(get_weather, city)
    except WeatherAPIError as error:
        weather = weather_api_error_message(error, city)
    except (URLError, TimeoutError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        LOGGER.warning("Scheduled weather lookup failed (%s)", type(error).__name__)
        weather = "Не удалось получить погоду. Попробуйте позже."

    try:
        await bot.send_message(
            chat_id=chat_id,
            text=f"☀️ Доброе утро!\n\n{weather}",
        )
    except TelegramError as error:
        LOGGER.warning("Scheduled Telegram delivery failed (%s)", type(error).__name__)
        return False
    return True


async def send_morning_messages(bot: Bot, subscribers: list[dict[str, int | str]]) -> int:
    sent = 0
    for subscriber in subscribers:
        sent += await send_morning_message(
            bot,
            subscriber["chat_id"],
            subscriber["city"],
        )
    return sent


async def _send(token: str) -> int:
    subscribers = await asyncio.to_thread(list_subscribers)
    if not subscribers:
        return 0

    async with Bot(token) as bot:
        return await send_morning_messages(bot, subscribers)


def main() -> None:
    required_variables = (
        "TELEGRAM_BOT_TOKEN",
        "WEATHER_API_KEY",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
    )
    missing = [name for name in required_variables if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"Не заданы переменные окружения: {', '.join(missing)}.")

    try:
        sent = asyncio.run(_send(os.environ["TELEGRAM_BOT_TOKEN"]))
    except (SubscriberStoreError, json.JSONDecodeError, UnicodeDecodeError) as error:
        status = error.http_status if isinstance(error, SubscriberStoreError) else None
        LOGGER.error("Could not load weather subscribers (status=%s)", status)
        raise SystemExit(1) from None
    print(f"Утренние сообщения отправлены: {sent}")


if __name__ == "__main__":
    main()
