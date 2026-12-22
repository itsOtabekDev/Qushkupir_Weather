import io
import json
import os
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from unittest.mock import AsyncMock, Mock, call, patch

import main
import send_morning_weather
import subscriber_store


class WeatherBotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        main._get_weather.cache_clear()
        main._get_forecast.cache_clear()
        env_patcher = patch.dict(os.environ, {"WEATHER_API_KEY": "test-weather-key"})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

    def test_main_uses_polling_outside_render(self) -> None:
        builder = Mock()
        application = Mock()
        builder.token.return_value = builder
        builder.build.return_value = application

        with patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": "test-placeholder",
                "WEATHER_API_KEY": "test-weather-key",
                "SUPABASE_URL": "https://example.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
            },
            clear=True,
        ):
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
            "WEATHER_API_KEY": "test-weather-key",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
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

    def test_main_requires_weather_api_key(self) -> None:
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-placeholder"}, clear=True):
            with self.assertRaisesRegex(SystemExit, "WEATHER_API_KEY"):
                main.main()

    def test_main_requires_subscriber_store_configuration(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "test-placeholder",
            "WEATHER_API_KEY": "test-weather-key",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(SystemExit, "SUPABASE_URL"):
                main.main()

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
        with patch("main.asyncio.to_thread", new=AsyncMock(return_value=None)) as store_call:
            with patch("main.send_weather", new_callable=AsyncMock) as send_weather:
                await main.handle_text(
                    SimpleNamespace(
                        message=city_message,
                        effective_chat=SimpleNamespace(id=123),
                    ),
                    context,
                )

        self.assertEqual(context.user_data["city"], "Ташкент")
        self.assertNotIn("awaiting_city", context.user_data)
        store_call.assert_awaited_once_with(subscriber_store.update_city, 123, "Ташкент")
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

    async def test_start_subscribes_chat_and_reports_schedule(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_chat=SimpleNamespace(id=123456, type="private"),
        )
        context = SimpleNamespace(user_data={})
        with patch("main.asyncio.to_thread", new=AsyncMock(return_value=None)) as store_call:
            await main.start(update, context)

        store_call.assert_awaited_once_with(
            subscriber_store.subscribe,
            123456,
        )
        self.assertIn("08:00 и 12:00", message.reply_text.await_args.args[0])

    async def test_start_does_not_subscribe_a_group_chat(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_chat=SimpleNamespace(id=-123456, type="group"),
        )
        with patch("main.asyncio.to_thread", new=AsyncMock()) as store_call:
            await main.start(update, SimpleNamespace(user_data={}))

        store_call.assert_not_awaited()
        self.assertIn("личном чате", message.reply_text.await_args.args[0])

    async def test_stop_removes_chat_from_morning_subscription(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_chat=SimpleNamespace(id=123456),
        )
        with patch("main.asyncio.to_thread", new=AsyncMock(return_value=None)) as store_call:
            await main.stop_morning_weather(update, SimpleNamespace())

        store_call.assert_awaited_once_with(subscriber_store.unsubscribe, 123456)
        self.assertIn("отключена", message.reply_text.await_args.args[0])

    def test_forecast_formats_three_days_using_mocked_responses(self) -> None:
        forecast = {
            "location": {"name": "Ташкент"},
            "forecast": {
                "forecastday": [
                    {
                        "date": "2026-12-22",
                        "day": {
                            "mintemp_c": -1,
                            "maxtemp_c": 4,
                            "daily_chance_of_rain": 0,
                            "condition": {"text": "Ясно"},
                        },
                    },
                    {
                        "date": "2026-12-23",
                        "day": {
                            "mintemp_c": 0,
                            "maxtemp_c": 5,
                            "daily_chance_of_rain": 10,
                            "condition": {"text": "Облачно"},
                        },
                    },
                    {
                        "date": "2026-12-24",
                        "day": {
                            "mintemp_c": 1,
                            "maxtemp_c": 6,
                            "daily_chance_of_rain": 40,
                            "condition": {"text": "Небольшой дождь"},
                        },
                    },
                ]
            },
        }
        response = io.BytesIO(json.dumps(forecast).encode("utf-8"))
        with patch("main.urlopen", return_value=response) as open_url:
            result = main.get_forecast("Ташкент")

        self.assertIn("📅 Прогноз на 3 дня · Ташкент", result)
        self.assertIn(
            "📆 24.12.2026\n  ☁️ Небольшой дождь\n  🌡 1–6 °C · 💧 Осадки: 40%",
            result,
        )
        params = parse_qs(urlparse(open_url.call_args.args[0]).query)
        self.assertEqual(params["days"], ["3"])
        self.assertEqual(params["q"], ["Ташкент"])
        self.assertEqual(params["key"], ["test-weather-key"])

    def test_qoshkopir_names_use_its_known_coordinates(self) -> None:
        for city in ("Кушкупир", "Qushkupir", "Qoʻshkoʻpir", "Ургенч, район Кушкупир"):
            with self.subTest(city=city):
                self.assertEqual(main.location_query(city), "41.533715,60.351907")

    def test_subscribe_uses_supabase_upsert_without_putting_key_in_url(self) -> None:
        env = {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }
        with patch.dict(os.environ, env, clear=True):
            with patch("subscriber_store.urlopen", return_value=io.BytesIO(b"")) as open_url:
                subscriber_store.subscribe(123456)

        request = open_url.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.get_header("Apikey"), "test-service-role-key")
        self.assertEqual(
            json.loads(request.data),
            {"chat_id": 123456},
        )
        self.assertNotIn("test-service-role-key", request.full_url)

    def test_list_subscribers_reads_every_page(self) -> None:
        env = {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }
        first_page = [{"chat_id": chat_id, "city": "Кушкупир"} for chat_id in range(1000)]
        last_page = [{"chat_id": 1000, "city": "Ташкент"}]
        responses = [
            io.BytesIO(json.dumps(first_page).encode("utf-8")),
            io.BytesIO(json.dumps(last_page).encode("utf-8")),
        ]
        with patch.dict(os.environ, env, clear=True):
            with patch("subscriber_store.urlopen", side_effect=responses) as open_url:
                subscribers = subscriber_store.list_subscribers()

        self.assertEqual(len(subscribers), 1001)
        self.assertEqual(open_url.call_count, 2)
        second_request = open_url.call_args_list[1].args[0]
        self.assertIn("offset=1000", second_request.full_url)

    def test_weather_for_qoshkopir_uses_its_coordinates(self) -> None:
        current = {
            "location": {"name": "Qoshkopir", "localtime": "2026-12-23 01:00"},
            "current": {
                "temp_c": 10,
                "humidity": 60,
                "feelslike_c": 9,
                "wind_kph": 5,
                "condition": {"text": "Ясно"},
            }
        }
        response = io.BytesIO(json.dumps(current).encode("utf-8"))
        with patch("main.urlopen", return_value=response) as open_url:
            result = main.get_weather("Ургенч, район Кушкупир")

        self.assertIn("Погода в Кушкупир", result)
        self.assertIn("📅 23.12.2026 · 01:00 (местное время)", result)
        self.assertIn("🌡 Температура: 10 °C", result)
        params = parse_qs(urlparse(open_url.call_args.args[0]).query)
        self.assertEqual(params["q"], ["41.533715,60.351907"])
        self.assertEqual(params["key"], ["test-weather-key"])

    def test_weather_is_cached_for_ten_minutes(self) -> None:
        current = {
            "location": {"name": "Кушкупир", "localtime": "2026-12-23 01:00"},
            "current": {
                "temp_c": 10,
                "humidity": 60,
                "feelslike_c": 9,
                "wind_kph": 5,
                "condition": {"text": "Ясно"},
            }
        }
        response = io.BytesIO(json.dumps(current).encode("utf-8"))
        with patch("main.time.time", return_value=1800):
            with patch("main.urlopen", return_value=response) as open_url:
                first = main.get_weather("Кушкупир")
                second = main.get_weather("Кушкупир")

        self.assertEqual(first, second)
        open_url.assert_called_once()

    def test_weatherapi_location_error_is_read_from_error_body(self) -> None:
        body = io.BytesIO(json.dumps({"error": {"code": 1006}}).encode("utf-8"))
        error = HTTPError("https://api.weatherapi.com", 400, "Bad Request", {}, body)
        with patch("main.urlopen", side_effect=error):
            with self.assertRaises(main.WeatherAPIError) as raised:
                main.get_weather("Несуществующий город")

        self.assertEqual(raised.exception.api_code, 1006)
        self.assertIn(
            "Не нашёл город",
            main.weather_api_error_message(raised.exception, "Несуществующий город"),
        )

    async def test_rate_limit_returns_a_friendly_message(self) -> None:
        for send_result in (main.send_weather, main.send_forecast):
            message = SimpleNamespace(reply_text=AsyncMock())
            error = main.WeatherAPIError(403, 2007)
            with patch("main.asyncio.to_thread", new=AsyncMock(side_effect=error)):
                await send_result(message, "Кушкупир")
            self.assertIn("лимит WeatherAPI", message.reply_text.await_args.args[0])

    async def test_morning_weather_is_sent_to_the_configured_chat(self) -> None:
        bot = SimpleNamespace(send_message=AsyncMock())
        with patch(
            "send_morning_weather.asyncio.to_thread",
            new=AsyncMock(return_value="🌦 Погода в Кушкупир"),
        ) as get_weather:
            sent = await send_morning_weather.send_morning_message(bot, 123456, "Кушкупир")

        get_weather.assert_awaited_once_with(send_morning_weather.get_weather, "Кушкупир")
        self.assertTrue(sent)
        bot.send_message.assert_awaited_once_with(
            chat_id=123456,
            text="☀️ Доброе утро!\n\n🌦 Погода в Кушкупир",
        )

    async def test_morning_weather_iterates_over_each_subscriber(self) -> None:
        bot = SimpleNamespace(send_message=AsyncMock())
        subscribers = [
            {"chat_id": 123, "city": "Кушкупир"},
            {"chat_id": 456, "city": "Ташкент"},
        ]
        with patch(
            "send_morning_weather.send_morning_message",
            new=AsyncMock(side_effect=[True, False]),
        ) as send_message:
            sent = await send_morning_weather.send_morning_messages(bot, subscribers)

        self.assertEqual(sent, 1)
        self.assertEqual(
            send_message.await_args_list,
            [
                call(bot, 123, "Кушкупир"),
                call(bot, 456, "Ташкент"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
