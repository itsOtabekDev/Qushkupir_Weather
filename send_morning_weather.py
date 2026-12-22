import asyncio
import os

from telegram import Bot

from main import DEFAULT_CITY, get_weather


async def send_morning_message(bot: Bot, chat_id: str, city: str) -> None:
    weather = await asyncio.to_thread(get_weather, city)
    await bot.send_message(
        chat_id=chat_id,
        text=f"☀️ Доброе утро!\n\n{weather}",
    )


async def _send(token: str, chat_id: str, city: str) -> None:
    async with Bot(token) as bot:
        await send_morning_message(bot, chat_id, city)


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Переменная окружения TELEGRAM_BOT_TOKEN не задана.")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not chat_id:
        raise SystemExit("Переменная окружения TELEGRAM_CHAT_ID не задана.")
    city = os.environ.get("MORNING_CITY") or DEFAULT_CITY
    asyncio.run(_send(token, chat_id, city))


if __name__ == "__main__":
    main()
