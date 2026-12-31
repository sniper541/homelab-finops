import os
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'app'))
import main
import service_auth


class BotIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_identity_comes_from_telegram_update_not_cached_internal_id(self):
        update=SimpleNamespace(effective_user=SimpleNamespace(id=123456))
        context=SimpleNamespace(user_data={'user_id':999})
        self.assertEqual(await main.ensure_user(update,context),123456)

    async def test_service_headers_and_endpoint(self):
        response = httpx.Response(200, json=[], request=httpx.Request("GET", "https://example.invalid"))
        client=AsyncMock()
        client.__aenter__.return_value=client
        client.request.return_value=response
        with patch.object(main,'authorization',AsyncMock(return_value='Bearer test-service-token')), patch.object(main.httpx,'AsyncClient',return_value=client):
            await main.api_request('GET','/categories',telegram_id=123456)
        call=client.request.call_args
        self.assertTrue(call.args[1].endswith('/bot/categories'))
        self.assertEqual(call.kwargs['headers'],{'Authorization':'Bearer test-service-token','X-Telegram-User-ID':'123456'})
        self.assertNotIn('params',call.kwargs)

    async def test_registration_does_not_choose_internal_identity(self):
        user=SimpleNamespace(id=123456,username='test',first_name='Example')
        with patch.object(main,'api_request',AsyncMock(return_value={'id':987})) as request:
            await main.get_or_create_user(user)
        self.assertEqual(request.call_args.kwargs['telegram_id'],123456)
        self.assertNotIn('telegram_id',request.call_args.kwargs['json'])
        self.assertNotIn('user_id',request.call_args.kwargs['json'])

    async def test_projected_token_rotation(self):
        with patch.object(service_auth.Path, "read_text", side_effect=["one", "two", ""]):
            self.assertEqual(await service_auth.authorization(), "Kubernetes one")
            self.assertEqual(await service_auth.authorization(), "Kubernetes two")
            with self.assertRaises(RuntimeError):
                await service_auth.authorization()


class PrivacyAndAmountTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_direct_private_updates(self):
        for kind, cid, uid, bot in [("group", -1, 2, False), ("supergroup", -2, 1, False),
                                    ("private", 2, 1, False), ("private", 1, 1, True),
                                    ("channel", -3, 1, False)]:
            for callback in (True, False):
                update = SimpleNamespace(effective_chat=SimpleNamespace(type=kind, id=cid),
                                         effective_user=SimpleNamespace(id=uid, is_bot=bot),
                                         callback_query=object() if callback else None,
                                         message=None if callback else object())
                with self.assertRaises(main.ApplicationHandlerStop):
                    await main.private_chat_only(update, None)

    async def test_inline_and_missing_sender_rejected(self):
        with self.assertRaises(main.ApplicationHandlerStop):
            await main.private_chat_only(SimpleNamespace(effective_chat=None, effective_user=None), None)

    async def test_direct_message_and_callback(self):
        for callback in (True, False):
            update = SimpleNamespace(effective_chat=SimpleNamespace(type="private", id=7),
                                     effective_user=SimpleNamespace(id=7, is_bot=False),
                                     callback_query=object() if callback else None,
                                     message=None if callback else object())
            await main.private_chat_only(update, None)

    def test_exact_input(self):
        for raw, expected in [("1 200,50", "1200.50"), ("0.01", "0.01"),
                              ("1 234,5", "1234.50"), ("999999999999.99", "999999999999.99")]:
            self.assertEqual(main.parse_amount(raw), expected)

    def test_ambiguous_or_out_of_range(self):
        for raw in ("nan","inf","0","-1","1.234","1e4","1 23","1000000000000","1,0.2",""):
            with self.assertRaises(ValueError):
                main.parse_amount(raw)


class LedgerCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_balance_pagination(self):
        message = AsyncMock()
        update = SimpleNamespace(callback_query=None, effective_user=SimpleNamespace(id=123),
                                 effective_message=message)
        rows = [dict(id=i, name="Test", balance="-1234.0100", currency="RUB") for i in range(1,10)]
        with patch.object(main, "api_request", AsyncMock(return_value=rows)) as api:
            await main.balance(update, None)
        api.assert_awaited_once_with("GET","/wallets",telegram_id=123,params={"after":0,"limit":9})
        call = message.reply_text.call_args
        self.assertEqual(call.args[0].count("-1 234,01₽"),8)
        self.assertEqual(call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,"balance:8")

    async def test_command_direction(self):
        for command, expected in [("/income","income"), ("/expense@name","expense")]:
            message = AsyncMock()
            message.text = command
            update = SimpleNamespace(callback_query=None, message=message, effective_message=message,
                                     effective_user=SimpleNamespace(id=1))
            context = SimpleNamespace(user_data={"user_id": 1})
            self.assertEqual(await main.begin_transaction(update,context),main.AMOUNT)
            self.assertEqual(context.user_data["transaction_type"],expected)


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_displays_verified_sender_only(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(id=543210, is_bot=False)
        update = SimpleNamespace(effective_user=user, effective_message=message,
                                 effective_chat=SimpleNamespace(type="private", id=user.id),
                                 message=message, callback_query=None)
        context = SimpleNamespace(user_data={"user_id": 999999})
        await main.private_chat_only(update, context)
        await main.settings(update, context)
        call = message.reply_text.await_args
        self.assertIn("543210", call.args[0])
        self.assertNotIn("999999", call.args[0])
        self.assertTrue(call.kwargs["protect_content"])


class QuickExpenseTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_text_expense_writes_once_without_confirmation(self):
        message = AsyncMock()
        message.text = "500 fuel"
        update = SimpleNamespace(callback_query=None, message=message, effective_message=message,
                                 effective_user=SimpleNamespace(id=1), update_id=88)
        context = SimpleNamespace(user_data={})
        wallet = dict(id=3, name="Карта", balance="1500.00", currency="RUB")
        category = dict(id=5, name="Fuel", icon="⛽")
        with patch.object(main, "api_request", AsyncMock(side_effect=[
            [wallet], [category], {"ok": True}, {"valid": True}, {"id": 9}, [wallet]
        ])) as api:
            self.assertEqual(await main.quick_entry(update, context), main.ConversationHandler.END)
        entries = [call for call in api.await_args_list if call.args == ("POST", "/entries")]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].kwargs["update_id"], 88)
        self.assertEqual(entries[0].kwargs["json"]["category_id"], 5)
        self.assertEqual(entries[0].kwargs["json"]["wallet_id"], 3)
        self.assertIn("500₽", message.reply_text.call_args.args[0])
        self.assertNotIn("Подтвердить", str(message.reply_text.call_args))
        self.assertNotIn("draft", context.user_data)

    async def test_amount_alone_shows_category_before_wallet(self):
        message = AsyncMock()
        message.text = "500"
        update = SimpleNamespace(callback_query=None, message=message, effective_message=message,
                                 effective_user=SimpleNamespace(id=1), update_id=89)
        context = SimpleNamespace(user_data={})
        wallets = [dict(id=i, name=f"Счёт {i}", currency="RUB") for i in [3, 4]]
        category = dict(id=5, name="Fuel", icon="⛽")
        with patch.object(main, "api_request", AsyncMock(side_effect=[
            wallets, [category], {"ok": True}
        ])) as api:
            self.assertEqual(await main.quick_entry(update, context), main.CATEGORY)
        self.assertEqual(api.await_count, 3)
        markup = message.reply_text.call_args.kwargs["reply_markup"]
        button = markup.inline_keyboard[0][0]
        self.assertEqual(button.text, "⛽ Fuel")
        with patch.object(main, "api_request", AsyncMock(side_effect=[
            {"ok": True}, {"ok": True}, {"valid": True}, {"id": 9}, [dict(wallets[0], balance="0.00")]
        ])) as api:
            update.callback_query = SimpleNamespace(data=button.callback_data, answer=AsyncMock())
            self.assertEqual(await main.choose(update, context), main.WALLET)
            wallet_button = message.reply_text.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
            update.callback_query.data = wallet_button.callback_data
            self.assertEqual(await main.choose(update, context), main.ConversationHandler.END)
        self.assertEqual(sum(call.args == ("POST", "/entries") for call in api.await_args_list), 1)

    def test_receipt_currency_format(self):
        self.assertEqual(main.money_text("500.00", "RUB"), "500₽")
        self.assertEqual(main.money_text("-0.50", "RUB"), "-0,50₽")
        self.assertEqual(main.money_text("1234.10", "USD"), "1 234,10 USD")
