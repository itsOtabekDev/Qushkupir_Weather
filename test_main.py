import io
import json
import os
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import AsyncMock, Mock, patch

import main


class WeatherBotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        main.get_place.cache_clear()
        main._get_weather.cache_clear()
        main._get_forecast.cache_clear()

    def test_main_uses_polling_outside_render(self) -> None:
        builder = Mock()
        application = Mock()
        builder.token.return_value = builder
        builder.build.return_value = application

        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-placeholder"}, clear=True):
            with patch("main.Application.builder", return_value=builder):
                main.main()

        application.run_polling.assert_called_once_with()
        application.run_webhook.assert_not_called()

    def test_main_uses_webhook_on_render(self) -> None:
        builder = Mock()
        application = Mock()
        builder.token.return_value = builder
        builder.build.return_value = application
        webhook_secret = "a" * 64
        env = {
            "TELEGRAM_BOT_TOKEN": "test-placeholder",
            "TELEGRAM_WEBHOOK_SECRET": webhook_secret,
            "RENDER_EXTERNAL_URL": "https://qushkupir-weather-bot.onrender.com",
            "PORT": "10000",
        }

        with patch.dict(os.environ, env, clear=True):
            with patch("main.Application.builder", return_value=builder):
                main.main()

        application.run_webhook.assert_called_once_with(
            listen="0.0.0.0",
            port=10000,
            url_path=webhook_secret,
            webhook_url=f"{env['RENDER_EXTERNAL_URL']}/{webhook_secret}",
            secret_token=webhook_secret,
        )

    def test_keyboard_contains_all_requested_buttons(self) -> None:
        buttons = {
            button.text
            for row in main.main_keyboard().keyboard
            for button in row
        }
        self.assertEqual(
            buttons,
            {
                main.WEATHER_BUTTON,
                main.CITY_BUTTON,
                main.REFRESH_BUTTON,
                main.FORECAST_BUTTON,
                main.HELP_BUTTON,
            },
        )

    async def test_selecting_a_city_saves_it_and_requests_its_weather(self) -> None:
        context = SimpleNamespace(user_data={})
        select_message = SimpleNamespace(
            text=main.CITY_BUTTON,
            reply_text=AsyncMock(),
        )
        await main.handle_text(SimpleNamespace(message=select_message), context)
        self.assertTrue(context.user_data["awaiting_city"])

        city_message = SimpleNamespace(
            text="Ташкент",
            reply_text=AsyncMock(),
        )
        with patch("main.send_weather", new_callable=AsyncMock) as send_weather:
            await main.handle_text(SimpleNamespace(message=city_message), context)

        self.assertEqual(context.user_data["city"], "Ташкент")
        self.assertNotIn("awaiting_city", context.user_data)
        send_weather.assert_awaited_once_with(city_message, "Ташкент")

    async def test_weather_and_refresh_buttons_use_expected_city(self) -> None:
        context = SimpleNamespace(user_data={"city": "Самарканд"})
        weather_message = SimpleNamespace(text=main.WEATHER_BUTTON)
        refresh_message = SimpleNamespace(text=main.REFRESH_BUTTON)

        with patch("main.send_weather", new_callable=AsyncMock) as send_weather:
            await main.handle_text(SimpleNamespace(message=weather_message), context)
            send_weather.assert_awaited_once_with(weather_message, main.DEFAULT_CITY)

            context.user_data["city"] = "Самарканд"
            send_weather.reset_mock()
            await main.handle_text(SimpleNamespace(message=refresh_message), context)
            send_weather.assert_awaited_once_with(refresh_message, "Самарканд")

    async def test_forecast_and_help_buttons(self) -> None:
        context = SimpleNamespace(user_data={"city": "Самарканд"})
        forecast_message = SimpleNamespace(text=main.FORECAST_BUTTON)
        with patch("main.send_forecast", new_callable=AsyncMock) as send_forecast:
            await main.handle_text(SimpleNamespace(message=forecast_message), context)
        send_forecast.assert_awaited_once_with(forecast_message, "Самарканд")

        help_message = SimpleNamespace(text=main.HELP_BUTTON, reply_text=AsyncMock())
        await main.handle_text(SimpleNamespace(message=help_message), context)
        help_message.reply_text.assert_awaited_once_with(
            main.help_text(),
            reply_markup=main.main_keyboard(),
        )

    def test_forecast_formats_three_days_using_mocked_responses(self) -> None:
        place = {"results": [{"name": "Ташкент", "latitude": 41.3, "longitude": 69.2}]}
        forecast = {
            "daily": {
                "time": ["2026-12-22", "2026-12-23", "2026-12-24"],
                "temperature_2m_min": [-1, 0, 1],
                "temperature_2m_max": [4, 5, 6],
                "weather_code": [0, 3, 61],
                "precipitation_probability_max": [0, 10, 40],
            }
        }
        responses = [
            io.BytesIO(json.dumps(place).encode("utf-8")),
            io.BytesIO(json.dumps(forecast).encode("utf-8")),
        ]
        with patch("main.urlopen", side_effect=responses) as open_url:
            result = main.get_forecast("Ташкент")

        self.assertIn("Прогноз на 3 дня для Ташкент", result)
        self.assertIn("2026-12-24: Небольшой дождь, 1–6°C, осадки: 40%", result)
        self.assertIn("forecast_days=3", open_url.call_args_list[1].args[0])

    def test_qoshkopir_names_use_its_known_coordinates(self) -> None:
        for city in ("Кушкупир", "Qushkupir", "Qoʻshkoʻpir", "Ургенч, район Кушкупир"):
            with self.subTest(city=city), patch("main.urlopen") as open_url:
                place = main.get_place(city)

            self.assertEqual(place["name"], "Кушкупир")
            self.assertAlmostEqual(place["latitude"], 41.533715)
            self.assertAlmostEqual(place["longitude"], 60.351907)
            open_url.assert_not_called()

    def test_weather_for_qoshkopir_uses_its_coordinates(self) -> None:
        current = {
            "current": {
                "temperature_2m": 10,
                "relative_humidity_2m": 60,
                "apparent_temperature": 9,
                "wind_speed_10m": 5,
                "weather_code": 0,
            }
        }
        response = io.BytesIO(json.dumps(current).encode("utf-8"))
        with patch("main.urlopen", return_value=response) as open_url:
            result = main.get_weather("Ургенч, район Кушкупир")

        self.assertIn("Погода в Кушкупир", result)
        self.assertIn("41.533715", open_url.call_args.args[0])
        self.assertIn("60.351907", open_url.call_args.args[0])

    def test_weather_is_cached_for_ten_minutes(self) -> None:
        current = {
            "current": {
                "temperature_2m": 10,
                "relative_humidity_2m": 60,
                "apparent_temperature": 9,
                "wind_speed_10m": 5,
                "weather_code": 0,
            }
        }
        response = io.BytesIO(json.dumps(current).encode("utf-8"))
        with patch("main.time.time", return_value=1800):
            with patch("main.urlopen", return_value=response) as open_url:
                first = main.get_weather("Кушкупир")
                second = main.get_weather("Кушкупир")

        self.assertEqual(first, second)
        open_url.assert_called_once()

    async def test_rate_limit_returns_a_friendly_message(self) -> None:
        for send_result in (main.send_weather, main.send_forecast):
            message = SimpleNamespace(reply_text=AsyncMock())
            error = HTTPError("https://api.open-meteo.com", 429, "Too Many Requests", {}, None)
            with patch("main.asyncio.to_thread", new=AsyncMock(side_effect=error)):
                await send_result(message, "Кушкупир")
            self.assertIn("ограничил запросы", message.reply_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
