"""Run explicitly with both dependency sets against disposable finops_test only."""
import sys
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from app.main import app
from telegram import Update

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bot" / "app"))
import gateway
import main as bot


@pytest.mark.anyio
async def test_bot_to_ledger(client, users, issue_token, monkeypatch):
    service = issue_token(azp="finops-bot", resource_access={"finops-api":{"roles":["telegram-bot"]}})
    owner, other = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    replies = []
    person = dict(id=10101, is_bot=False, first_name="Demo")
    message = dict(message_id=7, date=100, chat=dict(id=10101, type="private"), **{"from":person})
    identity = dict(id=gateway.BOT_ID, is_bot=True, first_name="Demo", username="sniper541_finops_bot")

    def serve(request):
        if request.url.path == "/getMe":
            result = identity
        elif request.url.path == "/answerCallbackQuery":
            result = True
        else:
            assert request.url.path == "/sendMessage"
            replies.append(parse_qs(request.content.decode())["text"][0])
            result = message
        return httpx.Response(200, json={"ok":True,"result":result})

    worker = gateway.Worker(gateway.ORIGIN, "a"*64, httpx.MockTransport(serve))
    application = bot.build(worker)
    await application.initialize()
    monkeypatch.setattr(bot, "access_token", AsyncMock(return_value=service))
    original = httpx.AsyncClient
    monkeypatch.setattr(bot, "API_URL", "https://test.invalid")
    monkeypatch.setattr(bot.httpx, "AsyncClient", lambda **kw:original(transport=httpx.ASGITransport(app=app),**kw))

    async def dispatch(i, text, callback=False):
        if callback:
            body = {"callback_query":dict(id=str(i),data=text,message=message,chat_instance="test",**{"from":person})}
        else:
            body = {"message":dict(message,text=text)}
            if text.startswith("/"):
                body["message"]["entities"] = [dict(type="bot_command",offset=0,length=len(text))]
        n=len(replies)
        await application.process_update(Update.de_json(dict(update_id=i,**body),application.bot))
        assert len(replies)==n+1 and "Не удалось" not in replies[-1]

    try:
        await dispatch(1,"/start")
        for i,kind,money in [(2,"income","15,77"),(6,"expense","4,55")]:
            cat = (await client.post("/categories",headers=owner,json={"type":kind,"name":kind})).json()
            await dispatch(i,"add_"+kind,True)
            await dispatch(i+1,money)
            await dispatch(i+2,"category:"+str(cat["id"]),True)
            await dispatch(i+3,"-")
            assert "добавлен" in replies[-1]
        await dispatch(10,"report",True)
        assert "11.22" in replies[-1]
        await dispatch(11,"transactions",True)
        for i,period in enumerate(["day","week","month","year"],start=12):
            await dispatch(i,"period:"+period,True)
            assert "11.22" in replies[-1] and "Europe/Moscow" in replies[-1]
            assert "Валюта не указана" in replies[-1]
        rows = (await client.get("/transactions",headers=owner)).json()
        assert sorted(r["amount_text"] for r in rows)==["15.77","4.55"]
        assert (await client.get("/transactions",headers=other)).json()==[]
    finally:
        await application.shutdown()
