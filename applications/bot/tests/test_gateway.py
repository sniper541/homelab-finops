import asyncio
import os
import pathlib
from urllib.parse import parse_qs
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from telegram.error import BadRequest, Conflict, Forbidden, InvalidToken, NetworkError, RetryAfter, TimedOut
from telegram import Update

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "app"))
import gateway as gw
import main


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.secret = "a" * 64
        self.bot = dict(id=gw.BOT_ID, is_bot=True, first_name="Test", username="sniper541_finops_bot")
        self.msg = {"message_id":1, "date":100, "chat":{"id":123,"type":"private"},
                    "from":{"id":123,"is_bot":False,"first_name":"Demo"}}
        self.responses = {"getMe":self.bot,"getWebhookInfo":{"url":"","has_custom_certificate":False,
                          "pending_update_count":0},"getUpdates":[],"sendMessage":self.msg,
                          "answerCallbackQuery":True, "sendDocument":self.msg}
        self.worker = gw.Worker(gw.ORIGIN,self.secret,httpx.MockTransport(self.respond))
        self.app = main.build(self.worker)
        await self.app.initialize()

    def respond(self, req):
        self.assertEqual(req.headers["Authorization"], "Bearer "+self.secret)
        self.assertEqual(str(req.url).split("?")[0], gw.ORIGIN+req.url.path)
        self.assertRegex(req.url.path, r"^/[a-zA-Z]+$")
        self.assertNotIn(self.secret,str(req.url))
        self.calls.append(req)
        reply = self.responses[req.url.path[1:]]
        if isinstance(reply,Exception):
            raise reply
        if isinstance(reply,httpx.Response):
            return reply
        return httpx.Response(200,json={"ok":True,"result":reply})

    async def asyncTearDown(self):
        await self.app.shutdown()
        await self.worker.shutdown()

    async def test_reminder_timeout_does_not_send_again(self):
        claim = {"claim_id": "test-claim", "telegram_id": 123}
        claim_api = AsyncMock(side_effect=[[claim], []])
        offset = len(self.calls)
        self.responses["sendMessage"] = httpx.ReadTimeout("missing receipt")
        with patch.object(main, "api_request", claim_api):
            await main.deliver_subscription_reminders(self.app.bot)
            await main.deliver_subscription_reminders(self.app.bot)

        self.assertEqual([call.url.path for call in self.calls[offset:]], ["/sendMessage"])
        self.assertEqual([call.args for call in claim_api.await_args_list],
                         [("POST", "/plans/reminders/claim")] * 2)

    async def test_sdk(self):
        b=self.app.bot
        await b.get_updates(timeout=45)
        self.assertEqual(self.calls[-1].extensions["timeout"]["read"],65)
        self.assertIn("application/json",self.calls[-1].headers["Content-Type"])
        await b.send_message(123,"test")
        self.assertIn("urlencoded",self.calls[-1].headers["Content-Type"])
        await b.send_document(123,b"test",filename="test.txt")
        self.assertIn("multipart",self.calls[-1].headers["Content-Type"])
        await self.worker.do_request(gw.ORIGIN+"/getMe","GET")
        self.assertEqual(self.calls[-1].method,"GET")

    def test_cabinet_button_tracks_rollout_flag(self):
        with patch.dict(os.environ, {"FINOPS_MINIAPP": ""}):
            button = main.main_menu().inline_keyboard[-1][0]
            self.assertEqual(button.url, f"{main.WEB_URL}/")
            self.assertIsNone(button.web_app)
        with patch.dict(os.environ, {"FINOPS_MINIAPP": "enabled"}):
            button = main.main_menu().inline_keyboard[-1][0]
            self.assertIsNone(button.url)
            self.assertEqual(button.web_app.url, f"{main.WEB_URL}/miniapp")
            self.assertFalse(any(key.url for row in main.more_menu().inline_keyboard for key in row))

    async def test_private_start_and_callback(self):
        m={**self.msg,"text":"/start","entities":[{"type":"bot_command","offset":0,"length":6}]}
        with patch.object(main,"api_request",AsyncMock(return_value={"id":1})):
            await self.app.process_update(Update.de_json({"update_id":100,"message":m},self.app.bot))
        self.assertIn(b"inline_keyboard",self.calls[-1].content)
        cb={"id":"abc","data":"settings","from":self.msg["from"],"message":self.msg,"chat_instance":"test"}
        await self.app.process_update(Update.de_json({"update_id":101,"callback_query":cb},self.app.bot))
        self.assertEqual([x.url.path for x in self.calls[-2:]],["/answerCallbackQuery","/sendMessage"])

    async def test_menu_edits_or_recovers_without_repeating_an_uncertain_request(self):
        sender = self.msg["from"]
        protected = {**self.msg, "from": self.bot, "has_protected_content": True}
        self.responses["editMessageText"] = protected
        report = {"totals": [{"currency": "USD", "income": "10.00", "expense": "2.00"}]}
        api = AsyncMock(return_value=report)
        for i, (message, result, expected) in enumerate((
            (protected, protected, ["/editMessageText"]),
            (protected, httpx.Response(400, json={"ok": False, "description": "Bad Request: message to edit not found"}),
             ["/editMessageText", "/sendMessage"]),
            ({**protected, "date": 0}, protected, ["/sendMessage"]),
            (protected, httpx.Response(400, json={"ok": False, "description": "Bad Request: message is not modified"}),
             ["/editMessageText"]),
            (protected, httpx.ReadTimeout("missing receipt"), ["/editMessageText"]),
        ), start=200):
            self.responses["editMessageText"] = result
            cb = dict(id=str(i), data="nav:home", message=message, chat_instance="test", **{"from": sender})
            offset = len(self.calls)
            with patch.object(main, "api_request", api):
                await self.app.process_update(Update.de_json({"update_id": i, "callback_query": cb}, self.app.bot))
            calls = self.calls[offset:]
            self.assertEqual([x.url.path for x in calls], ["/answerCallbackQuery", *expected])
            fields = parse_qs(calls[-1].content.decode())
            self.assertIn("Доходы 10 USD · Расходы 2 USD", fields["text"][0])
            if expected[-1] == "/sendMessage":
                self.assertEqual(fields["protect_content"], ["true"])
        for request in api.await_args_list:
            self.assertEqual(request.args, ("GET", "/reports/period"))

    async def test_menu_keeps_actions_when_finops_api_times_out(self):
        cb = dict(id="test", data="nav:home", message=self.msg, chat_instance="test", **{"from": self.msg["from"]})
        with patch.object(main, "api_request", AsyncMock(side_effect=httpx.ReadTimeout("timeout"))):
            await self.app.process_update(Update.de_json({"update_id": 201, "callback_query": cb}, self.app.bot))
        fields = parse_qs(self.calls[-1].content.decode())
        self.assertIn("Итоги временно недоступны", fields["text"][0])
        self.assertIn("add_expense", fields["reply_markup"][0])

    async def test_destination(self):
        for suffix in [".invalid/getMe","/botsecret/getMe","/file/bot/123","/getMe?token=x","/../getMe"]:
            with self.assertRaises(NetworkError):
                await self.worker.do_request(gw.ORIGIN+suffix,"POST")
        with self.assertRaises(ValueError):
            gw.Worker(gw.ORIGIN+".invalid", self.secret)
        self.responses["getUpdates"]=httpx.Response(307,headers={"Location":"https://example.invalid/"})
        with self.assertRaises(NetworkError):
            await self.app.bot.get_updates()
        self.assertEqual(len(self.calls),2)

    async def test_errors(self):
        for code,error in [(401,InvalidToken),(403,Forbidden),(409,Conflict),(429,RetryAfter),
                           (500,NetworkError),(502,NetworkError),(503,NetworkError),(504,NetworkError)]:
            self.responses["getUpdates"]=httpx.Response(code,text="sensitive")
            with self.assertRaises(error) as ctx:
                await self.app.bot.get_updates()
            self.assertNotIn("sensitive",str(ctx.exception))
            self.assertGreaterEqual(gw.delay_for(ctx.exception,1),300 if code<500 else 1)
        self.responses["getUpdates"]=httpx.Response(429,json={"parameters":{"retry_after":33}})
        with self.assertRaises(RetryAfter) as ctx:
            await self.app.bot.get_updates()
        self.assertGreaterEqual(gw.delay_for(ctx.exception,1),33)

    async def test_reconnect_and_offset(self):
        stop=asyncio.Event()
        up=SimpleNamespace(update_id=22,callback_query=None)
        async def end(**kwargs):
            stop.set()
            return []
        calls=[]
        async def get(**kwargs):
            calls.append(kwargs)
            if len(calls)==1:
                raise TimedOut()
            if len(calls)==2:
                return [up,up]
            return await end(**kwargs)
        app=SimpleNamespace(initialize=AsyncMock(),process_update=AsyncMock(),
            bot=SimpleNamespace(id=gw.BOT_ID,username=self.bot["username"],get_updates=get,
                get_webhook_info=AsyncMock(return_value=SimpleNamespace(url=""))))
        with tempfile.TemporaryDirectory() as tmp, patch.object(gw,"HEARTBEAT",pathlib.Path(tmp)/"ok"), patch.object(gw,"delay_for",return_value=0):
            await asyncio.wait_for(gw.poll(app,stop),2)
        app.process_update.assert_awaited_once_with(up)
        self.assertEqual(calls[-1]["offset"],23)

    async def test_stable_transaction_key(self):
        client=AsyncMock()
        client.__aenter__.return_value=client
        client.request.return_value=httpx.Response(200,json={},request=httpx.Request("POST","https://example.invalid"))
        with patch.object(main,"authorization",AsyncMock(return_value="Bearer test")),patch.object(main.httpx,"AsyncClient",return_value=client):
            for i in [3,3,4]:
                await main.api_request("POST","/transactions",telegram_id=123,update_id=i)
        keys=[c.kwargs["headers"]["Idempotency-Key"] for c in client.request.await_args_list]
        self.assertEqual(keys[0],keys[1])
        self.assertNotEqual(keys[1],keys[2])

    async def test_stale_ack_does_not_block_buttons(self):
        for error in [TimedOut(),BadRequest("expired"),asyncio.TimeoutError()]:
            query=SimpleNamespace(answer=AsyncMock(side_effect=error),data="balance:0")
            msg=AsyncMock()
            update=SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=1),effective_message=msg)
            with patch.object(main,"api_request",AsyncMock(return_value=[])):
                await main.balance(update,None)
                await main.settings(update,None)
            self.assertEqual(msg.reply_text.await_count,2)

    async def test_lost_confirmation_ends_transaction(self):
        import time
        msg=SimpleNamespace(reply_text=AsyncMock(side_effect=TimedOut()))
        query=SimpleNamespace(answer=AsyncMock(),data="save:abcdef012345")
        update=SimpleNamespace(update_id=11, effective_user=SimpleNamespace(id=1),
            effective_message=msg,callback_query=query)
        draft=dict(key=10,nonce="abcdef012345",expires=time.monotonic()+60,
                   category={1:"Demo"},wallet={2:"Cash"},currencies={2:"RUB"},day="today",
                   data=dict(type="expense",amount="2.00",category_id=1,wallet_id=2))
        ctx=SimpleNamespace(user_data=dict(draft=draft))
        with patch.object(main,"api_request",AsyncMock(side_effect=[{"valid":True},{"id":42},[]])) as api:
            self.assertEqual(await main.choose(update,ctx),main.ConversationHandler.END)
        self.assertNotIn("draft",ctx.user_data)
        self.assertEqual(api.await_args_list[1].kwargs["update_id"],10)
        self.assertEqual([call.args[0] for call in api.await_args_list],["DELETE","POST","GET"])
        msg.reply_text.assert_awaited_once()

    def test_quick(self):
        for raw,expected in [("500 продукты",("expense","500.00","продукты",False)),
                             ("-2 500,50 Такси вчера",("expense","2500.50","такси",True)),
                             ("+150000 зарплата",("income","150000.00","зарплата",False))]:
            self.assertEqual(main.parse_quick(raw),expected)
        for raw in ("0 тест","1 23 такси","2.555 еда","1e5","--100"):
            with self.assertRaises(ValueError):
                main.parse_quick(raw)

    async def test_forwarded_expense_list_uses_original_date_and_categories(self):
        update = Update.de_json({"update_id": 45, "message": {
            **self.msg, "text": "1 000 бензин\n\n200,50 ЕДА",
            "forward_origin": {"type": "user", "date": 60, "sender_user": self.msg["from"]},
        }}, self.app.bot)
        wallets = [{"id": 8}]
        categories = [{"id": 11, "name": "Fuel"}, {"id": 12, "name": "Food"}]
        with patch.object(main, "api_request", AsyncMock(side_effect=[
            wallets, categories, httpx.ReadTimeout("retry"), {"count": 2},
        ])) as api:
            await self.app.process_update(update)
        first_write, retry = api.await_args_list[-2:]
        self.assertEqual(first_write, retry)
        self.assertEqual(first_write.args, ("POST", "/entries/batch"))
        self.assertEqual(first_write.kwargs["update_id"], 45)
        self.assertEqual(first_write.kwargs["json"], {"entries": [
            dict(type="expense", wallet_id=8, category_id=11, amount="1000.00", occurred_at="1970-01-01T00:01:00+00:00"),
            dict(type="expense", wallet_id=8, category_id=12, amount="200.50", occurred_at="1970-01-01T00:01:00+00:00"),
        ]})
        self.assertIn("Расходов записано: 2", parse_qs(self.calls[-1].content.decode())["text"][0])

    async def test_expense_list_rejects_unknown_category_without_writes(self):
        update = Update.de_json({"update_id": 46, "message": {
            **self.msg, "text": "1000 бензин\n200 несуществующая",
        }}, self.app.bot)
        with patch.object(main, "api_request", AsyncMock(side_effect=[
            [{"id": 8}], [{"id": 11, "name": "Бензин"}],
        ])) as api:
            await self.app.process_update(update)
        self.assertEqual([call.args[0] for call in api.await_args_list], ["GET", "GET"])
        reply = parse_qs(self.calls[-1].content.decode())["text"][0]
        self.assertIn("Строка 2", reply)
        self.assertIn("Список не записан", reply)

    async def test_month_callback(self):
        msg=AsyncMock()
        query=SimpleNamespace(answer=AsyncMock(),data="period:month")
        update=SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=1),effective_message=msg)
        report=dict(start="2024-02-01",end="2024-02-29",timezone="Europe/Moscow",totals=[])
        with patch.object(main,"api_request",AsyncMock(return_value=report)) as api:
            await main.period_report(update,None)
        api.assert_awaited_once_with("GET","/reports/period",telegram_id=1,params={"period":"month","details":True})
        self.assertIn("операций нет",msg.reply_text.await_args.args[0])
        self.assertTrue(msg.reply_text.await_args.kwargs["protect_content"])


class ReminderTests(unittest.TestCase):
    def test_due_and_budget_only(self):
        item = dict(due=True,available=False,next_due="2024-01-31",type="expense",name="Demo",amount="2.00")
        rows = main.reminder_lines(dict(rules=[item,dict(item,due=False)],
            budgets=[dict(state="over",remaining="-1.01",name=None),
                     dict(state="near",remaining="0.10",name="Demo"),dict(state="ok")]))
        self.assertEqual(len(rows),3)
        self.assertIn("проверьте счёт",rows[0])
        self.assertIn("превышение 1.01",rows[1])
        self.assertIn("осталось 0.10",rows[2])
