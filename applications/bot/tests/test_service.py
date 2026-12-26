import os
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'app'))
os.environ.setdefault('TELEGRAM_BOT_TOKEN','test-only-not-a-real-token')
import main
import service_auth


class BotIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_identity_comes_from_telegram_update_not_cached_internal_id(self):
        update=SimpleNamespace(effective_user=SimpleNamespace(id=123456))
        context=SimpleNamespace(user_data={'user_id':999})
        self.assertEqual(await main.ensure_user(update,context),123456)

    async def test_service_headers_and_endpoint(self):
        response=MagicMock()
        response.json.return_value=[]
        client=AsyncMock()
        client.__aenter__.return_value=client
        client.request.return_value=response
        with patch.object(main,'access_token',AsyncMock(return_value='test-service-token')), patch.object(main.httpx,'AsyncClient',return_value=client):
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

    async def test_service_token_cache_and_renewal(self):
        service_auth._token=None
        response=MagicMock()
        response.json.return_value={'access_token':'test-service-token','expires_in':300}
        client=AsyncMock()
        client.__aenter__.return_value=client
        client.post.return_value=response
        with patch.dict(os.environ,{'KEYCLOAK_TOKEN_URL':'https://identity.invalid/token','KEYCLOAK_CLIENT_SECRET':'nonfunctional-test-value'}), patch.object(service_auth.httpx,'AsyncClient',return_value=client):
            self.assertEqual(await service_auth.access_token(),'test-service-token')
            await service_auth.access_token()
            self.assertEqual(client.post.await_count,1)
            service_auth._expires=0
            await service_auth.access_token()
            self.assertEqual(client.post.await_count,2)
            self.assertEqual(client.post.call_args.kwargs['data']['grant_type'],'client_credentials')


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
        self.assertEqual(call.args[0].count("-1 234,01 RUB"),8)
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
