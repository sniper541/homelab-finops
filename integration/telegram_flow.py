"""Run explicitly with both dependency sets against disposable finops_test only."""
import sys
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from app import bot_identity
from app.main import app
from telegram import Update

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bot" / "app"))
import gateway
import main as bot


@pytest.mark.anyio
@pytest.mark.parametrize("kubernetes", [False, True])
async def test_bot_to_ledger(client, users, issue_token, monkeypatch, kubernetes):
    # Model normal pacing separately from the burst test.
    import itertools
    import throttle
    monkeypatch.setattr(throttle, "monotonic", itertools.count(1000).__next__)
    if kubernetes:
        monkeypatch.setenv("FINOPS_BOT_KUBERNETES_AUTH", "enabled")

        def review(token):
            assert token == "synthetic-pod-token"
            return {
                "authenticated": True,
                "audiences": ["finops-bot-api"],
                "user": {
                    "username": "system:serviceaccount:finops:finops-bot",
                    "extra": {"authentication.kubernetes.io/pod-uid": ["test-pod"]},
                },
            }

        monkeypatch.setattr(bot_identity, "_review", review)
        service = "Kubernetes synthetic-pod-token"
    else:
        service = "Bearer " + issue_token(
            azp="finops-bot", resource_access={"finops-api": {"roles": ["telegram-bot"]}}
        )
    owner, other = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    replies = []
    buttons = []
    person = dict(id=10101, is_bot=False, first_name="Demo")
    message = dict(message_id=7, date=100, chat=dict(id=10101, type="private"), **{"from":person})
    identity = dict(id=gateway.BOT_ID, is_bot=True, first_name="Demo", username="sniper541_finops_bot")

    protected = False

    def serve(request):
        nonlocal protected
        if request.url.path == "/getMe":
            result = identity
        elif request.url.path == "/answerCallbackQuery":
            result = True
        else:
            assert request.url.path in ("/sendMessage", "/editMessageText")
            import json
            fields=parse_qs(request.content.decode())
            if request.url.path == "/sendMessage":
                protected = fields.get("protect_content") == ["true"]
            buttons.clear()
            for group in json.loads(fields.get("reply_markup",["{}"])[0]).get("inline_keyboard",[]):
                buttons.extend(b.get("callback_data","") for b in group)
            replies.append(parse_qs(request.content.decode())["text"][0])
            result = message
        return httpx.Response(200, json={"ok":True,"result":result})

    worker = gateway.Worker(gateway.ORIGIN, "a"*64, httpx.MockTransport(serve))
    application = bot.build(worker)
    await application.initialize()
    monkeypatch.setattr(bot, "authorization", AsyncMock(return_value=service))
    original = httpx.AsyncClient
    monkeypatch.setattr(bot, "API_URL", "https://test.invalid")
    monkeypatch.setattr(bot.httpx, "AsyncClient", lambda **kw:original(transport=httpx.ASGITransport(app=app),**kw))

    async def dispatch(i, text, callback=False):
        if callback:
            body = {"callback_query":dict(id=str(i),data=text,message=dict(message, has_protected_content=protected),chat_instance="test",**{"from":person})}
        else:
            body = {"message":dict(message,text=text)}
            if text.startswith("/"):
                body["message"]["entities"] = [dict(type="bot_command",offset=0,length=len(text.split()[0]))]
        n=len(replies)
        await application.process_update(Update.de_json(dict(update_id=i,**body),application.bot))
        assert len(replies)==n+1 and "Не удалось" not in replies[-1]

    try:
        await dispatch(1,"/start")
        assert "Текущий месяц" in replies[-1]
        assert {"add_income", "add_expense", "transfer", "balance:0", "period:month", "transactions"} <= set(buttons)
        await dispatch(88, "nav:more", True)
        assert {"plans", "reminders:0", "settings", "nav:home"} <= set(buttons)
        await dispatch(89, "nav:home", True)
        assert "Текущий месяц" in replies[-1]

        async def click(action):
            key = next(x for x in buttons if ":"+action+":" in x)
            assert len(key.encode()) <= 64
            await dispatch(200+len(replies),key,True)
            return key

        await dispatch(90,"/resume")
        assert "черновиков нет" in replies[-1] and "/setup" in replies[-1]
        await dispatch(91,"500 продукты")
        assert "Черновик не создан" in replies[-1]
        await dispatch(100,"setup",True)
        await click("cash")
        assert "Счёт создан" in replies[-1]
        await dispatch(102,"/setup")
        await click("defaults")
        assert "Добавлено" in replies[-1]
        for i,kind,money in [(2,"income","15,77"),(7,"expense","4,55")]:
            cat = (await client.post("/categories",headers=owner,json={"type":kind,"name":kind})).json()
            await dispatch(i,"add_"+kind,True)
            await dispatch(i+1,money)
            await dispatch(i+2,next(b for b in buttons if b.startswith("category:") and b.endswith(":"+str(cat["id"]))),True)
            if kind == "income":
                await dispatch(i+3, next(b for b in buttons if b.startswith("skip_note:")), True)
            else:
                await dispatch(i+3, "-")
            assert "Подтвердить" in replies[-1]
            before=len((await client.get("/transactions",headers=owner)).json())
            assert before==(0 if kind=="income" else 1)
            final=next(b for b in buttons if b.startswith("save:"))
            await dispatch(i+4,final,True)
            assert "добавлен" in replies[-1]
            await dispatch(i+40,final,True)
            assert len((await client.get("/transactions",headers=owner)).json())==before+1
        await dispatch(10,"report",True)
        assert "11.22" in replies[-1]
        await dispatch(11,"transactions",True)
        for i,period in enumerate(["day","week","month","year"],start=12):
            await dispatch(i,"period:"+period,True)
            assert "11.22" in replies[-1] and "Europe/Moscow" in replies[-1]
            assert "RUB" in replies[-1]
        rows = (await client.get("/transactions",headers=owner)).json()
        assert all(r["wallet_id"] and r["source"]=="telegram" for r in rows)
        assert (await client.get("/wallets",headers=owner)).json()[0]["balance"].startswith("11.22")
        await dispatch(150,"period:quarter",True)
        assert "11.22" in replies[-1] and "Доля накоплений" in replies[-1]
        assert "Крупнейший расход" in replies[-1] and "Прошлый период" in replies[-1]
        await dispatch(154,"period:half",True)
        assert "Полугодие" in replies[-1] and "11.22" in replies[-1]
        await dispatch(151,"period:prev_month",True)
        assert "Прошлый месяц" in replies[-1]
        await dispatch(152,"/stats 01.02.2024 29.02.2024")
        assert "2024-02-29" in replies[-1]
        await dispatch(153,"/stats 31.02.2024 01.03.2024")
        assert "Укажите" in replies[-1]
        await dispatch(50,"500 продукты")
        assert "Подтвердить" in replies[-1]
        old = next(b for b in buttons if b.startswith("save:"))
        await application.shutdown()
        mock_client = bot.httpx.AsyncClient
        monkeypatch.setattr(bot.httpx,"AsyncClient",original)
        worker = gateway.Worker(gateway.ORIGIN, "a"*64, httpx.MockTransport(serve))
        application = bot.build(worker)
        await application.initialize()
        monkeypatch.setattr(bot.httpx,"AsyncClient",mock_client)
        await dispatch(68, "nav:resume", True)
        assert "Подтвердить" in replies[-1] and "Продукты" in replies[-1]
        assert old not in buttons
        await dispatch(69,old,True)
        assert "устарела" in replies[-1]
        await dispatch(51,"/cancel")
        await dispatch(70,"/resume")
        assert "черновиков нет" in replies[-1]
        await dispatch(53,old,True)
        assert "устарела" in replies[-1]
        await dispatch(54,"-2 500,50 такси вчера")
        assert "2500.50" in replies[-1] and "Такси" in replies[-1]
        await dispatch(55,old,True)
        assert "устарела" in replies[-1]
        await dispatch(56,"/cancel")
        import uuid
        second_wallet = await client.post("/wallets",headers={**owner,"Idempotency-Key":str(uuid.uuid4())},
            json=dict(kind="card",name="Card",currency="RUB"))
        assert second_wallet.status_code == 200
        await dispatch(57,"+100 зарплата")
        options = [b for b in buttons if b.startswith("wallet:")]
        assert len(options) == 2
        await dispatch(58,options[1],True)
        assert "Card" in replies[-1] and "Зарплата" in replies[-1]
        await dispatch(59,next(b for b in buttons if b.startswith("discard:")),True)
        assert len((await client.get("/transactions",headers=owner)).json()) == 2
        for path in ("/bot/entries","/bot/categories/defaults"):
            assert (await client.post(path,headers=owner,json={})).status_code in (401,403)
        await dispatch(60,"/transfer")
        await dispatch(61,"2,10")
        source = next(b for b in buttons if b.startswith("wallet:"))
        await dispatch(62,source,True)
        destinations = [b for b in buttons if b.startswith("wallet:")]
        assert len(destinations)==1 and destinations[0].split(":")[-1]!=source.split(":")[-1]
        await dispatch(63,source,True)
        assert "устарела" in replies[-1]
        await dispatch(64,destinations[0],True)
        assert "Подтвердить" in replies[-1] and "Card" in replies[-1]
        save = next(b for b in buttons if b.startswith("save:"))
        async def balances():
            return [w["balance"] for w in (await client.get("/wallets",headers=owner)).json()]
        assert await balances()==["11.2200","0.0000"]
        await dispatch(65,save,True)
        assert "Перевод учтён" in replies[-1]
        await dispatch(66,save,True)
        assert await balances()==["9.1200","2.1000"]
        holdings=(await client.get("/wallets/totals",headers=owner)).json()
        assert holdings==[dict(currency="RUB",accounts=2,balance="11.2200")]
        assert (await client.get("/wallets/totals",headers=other)).json()==[]
        await dispatch(67,"report",True)
        assert "11.22" in replies[-1]
        await dispatch(52,"/plans")
        assert "Планы" in replies[-1]
        assert sorted(r["amount_text"] for r in rows)==["15.77","4.55"]
        assert (await client.get("/transactions",headers=other)).json()==[]

        await dispatch(180,"/categories")
        await click("expense")
        await click("new")
        await dispatch(181,"Тест покупки")
        await click("icons")
        await click("icon")
        await click("color")
        assert "Создать?" in replies[-1]
        async def library():
            return (await client.get("/categories",headers=owner)).json()
        assert not any(c["name"]=="Тест покупки" for c in await library())
        save_category = await click("save")
        assert "Готово" in replies[-1]
        await dispatch(182,save_category,True)
        assert "устарела" in replies[-1]
        created = [c for c in await library() if c["name"]=="Тест покупки"]
        assert len(created)==1 and created[0]["icon"]=="🎬" and created[0]["color"]=="#18765A"
        assert not (await client.get("/categories",headers=other)).json()
        await dispatch(183,"categories",True)
        await click("expense")
        await click("item")
        first = next(c for c in await library() if c["type"]=="expense")
        await click("rename")
        await dispatch(184,"Старое название")
        assert (await client.patch("/categories/"+str(first["id"]),headers=owner,
            json={"name":"A Web change","version":first["version"]})).status_code==200
        await click("save")
        assert "актуальность" in replies[-1]
        assert next(c for c in await library() if c["id"]==first["id"])["name"]=="A Web change"
        await dispatch(185,"/categories")
        await click("expense")
        await click("item")
        await click("archive")
        await click("save")
        assert "Готово" in replies[-1]
        await dispatch(186,"/categories")
        await click("expense")
        await click("toggle")
        await click("item")
        await click("restore")
        await click("save")
        assert "Готово" in replies[-1]
        assert any(c["id"]==first["id"] for c in await library())

        await dispatch(300,"/history")
        await click("period")
        await click("open")
        assert "Наличные" in replies[-1]
        await click("filter")
        assert "по категории" in replies[-1]
        await click("open")
        await click("edit")
        await dispatch(301,"5,55")
        assert "Сохранить?" in replies[-1]
        assert await balances()==["9.1200","2.1000"]
        save_edit = await click("confirm")
        assert "Готово" in replies[-1]
        assert await balances()==["8.1200","2.1000"]
        await dispatch(302,save_edit,True)
        assert await balances()==["8.1200","2.1000"]
        await dispatch(307,"/history")
        await click("open")
        await click("trash")
        abandoned = next(b for b in buttons if ":confirm:" in b)
        await dispatch(308,"/cancel")
        await dispatch(309,abandoned,True)
        assert await balances()==["8.1200","2.1000"]
        await dispatch(303,"/history")
        await click("open")
        await click("trash")
        assert await balances()==["8.1200","2.1000"]
        await click("confirm")
        assert await balances()==["13.6700","2.1000"]
        await dispatch(304,"/history")
        trash = [b for b in buttons if ":filter:" in b][-1]
        await dispatch(305,trash,True)
        await click("open")
        await click("restore")
        await click("confirm")
        assert await balances()==["8.1200","2.1000"]
        await dispatch(306,"/history 01.01.2000 01.01.2001")
        assert "Нет операций" in replies[-1]
        others = {"Authorization":service,"X-Telegram-User-ID":"20202"}
        assert (await client.post("/bot/transactions/search",headers=others,
            json={"wallet_id":rows[0]["wallet_id"]})).json()==[]
        assert (await client.post("/bot/transactions/"+str(rows[0]["id"])+"/trash?version=1",
            headers=others)).status_code==404

        await dispatch(400,"/setup")
        await click("wallet")
        await click("kind")
        await dispatch(401,"Копилка")
        await dispatch(402,"1 234,56")
        assert "1234.56" in replies[-1]
        assert len(await balances())==2
        old_save = await click("save")
        assert "Счёт создан" in replies[-1]
        await dispatch(403,old_save,True)
        assert "устарела" in replies[-1]
        assert (await balances())[-1]=="1234.5600" and len(await balances())==3
        await dispatch(404,"/setup")
        await click("zone")
        await click("manual")
        await dispatch(405,"Asia/Tokyo")
        assert "Применить" in replies[-1]
        await click("apply")
        assert "сохранён" in replies[-1]
        await dispatch(406,"period:day",True)
        assert "Asia/Tokyo" in replies[-1]
        await dispatch(407,"/setup")
        await click("wallet")
        await dispatch(408,"/cancel")
        assert len(await balances())==3

        await dispatch(510,"/reminders")
        assert "Напоминания · 0" in replies[-1]
        scheduled = dict(wallet_id=rows[0]["wallet_id"],category_id=rows[0]["category"]["id"],
                         amount="2.00",cadence="month",first_due="2024-01-31")
        original_balances = await balances()
        assert (await client.post("/plans/rules",headers={**owner,"Idempotency-Key":str(uuid.uuid4())},json=scheduled)).status_code==200
        await dispatch(511,"reminders:0",True)
        assert "к подтверждению" in replies[-1] and "2024-01-31" in replies[-1]
        assert await balances()==original_balances

        usd_wallet = await client.post("/wallets", headers={**owner, "Idempotency-Key": str(uuid.uuid4())},
                                       json=dict(kind="card", name="Dollar card", currency="USD"))
        assert usd_wallet.status_code == 200
        usd_id = usd_wallet.json()["id"]
        rub_id = second_wallet.json()["id"]
        await dispatch(520, "/transfer")
        await dispatch(521, "2,05")
        await dispatch(522, next(b for b in buttons if b.startswith("wallet:") and b.endswith(f":{rub_id}")), True)
        await dispatch(523, next(b for b in buttons if b.startswith("wallet:") and b.endswith(f":{usd_id}")), True)
        assert "USD за 1 RUB" in replies[-1]
        await dispatch(524, "/resume")
        assert "USD за 1 RUB" in replies[-1]
        await dispatch(525, "0,05")
        save_fx = next(b for b in buttons if b.startswith("save:"))
        await dispatch(526, save_fx, True)
        assert "Перевод учтён" in replies[-1]
        await dispatch(527, save_fx, True)
        wallets = {w["id"]: w for w in (await client.get("/wallets", headers=owner)).json()}
        assert wallets[rub_id]["balance"] == "0.0500"
        assert wallets[usd_id]["balance"] == "0.1000"
        exported = (await client.get("/me/ledger.json", headers=owner)).json()
        fx, = (t for t in exported["transfers"] if t["to_currency"] == "USD")
        assert fx["amount"] == "2.0500" and fx["to_amount"] == "0.1000" and fx["rate_manual"]

        # A separate synthetic Telegram-only account, never the existing owner.
        import time
        from app.database import get_connection
        monkeypatch.setenv("FINOPS_LINKING", "enabled")
        person["id"] = message["chat"]["id"] = 90505
        await dispatch(20,"/start")
        await dispatch(21,"/link")
        first = replies[-1].splitlines()[-1]
        guest = {"Authorization":"Bearer "+issue_token(sid=str(uuid.uuid4()),auth_time=int(time.time()))}
        response = await client.post("/link/accept",headers=guest,json={"code":first})
        assert response.status_code == 200
        command = "/linkconfirm "+response.json()["code"]
        await dispatch(22,command)
        assert "Профиль связан" in replies[-1]
        assert (await client.get("/auth/me",headers=guest)).json()["telegram_id"] == 90505
        await dispatch(23,command)
        assert "недоступна" in replies[-1]
        with get_connection() as db:
            db.execute("UPDATE users SET telegram_id=NULL WHERE id=%s", (users[1]["id"],))
        person["id"] = message["chat"]["id"] = 90606
        web = {"Authorization":"Bearer "+issue_token(users[1]["sub"],sid=str(uuid.uuid4()),auth_time=int(time.time()))}
        first = (await client.post("/link/start",headers=web)).json()["code"]
        await dispatch(24,"/start connect")
        assert "Новый профиль не создан" in replies[-1]
        await dispatch(25,"/linkaccept "+first)
        second = replies[-1].splitlines()[-1]
        assert (await client.post("/link/confirm",headers=web,json={"code":second})).status_code == 200
        assert (await client.get("/auth/me",headers=web)).json()["telegram_id"] == 90606
    finally:
        await application.shutdown()
