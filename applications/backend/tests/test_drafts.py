import pytest
from app.database import get_connection


@pytest.mark.anyio
async def test_draft_owner_ttl(client,users,issue_token):
    token = issue_token(azp="finops-bot", resource_access={"finops-api":{"roles":["telegram-bot"]}})
    a,b = [{"Authorization":"Bearer "+token,"X-Telegram-User-ID":str(u["telegram_id"])} for u in users]
    path="/bot/draft"
    data=dict(kind="expense",amount="1.50",quick=True)
    assert (await client.get(path,headers={"Authorization":"Bearer "+issue_token(users[0]["sub"])})).status_code in (401,403)
    assert (await client.put(path+"/1",headers=a,json=dict(data,user_id=1))).status_code == 422
    assert (await client.put(path+"/1",headers=a,json=data)).status_code == 200
    assert (await client.get(path,headers=b)).json() is None
    assert not (await client.delete(path+"/1",headers=b)).json()["valid"]
    res=await client.get(path,headers=a)
    assert "no-store" in res.headers["cache-control"]
    assert res.json()["body"]==data and 0 < res.json()["seconds"] <= 600
    assert (await client.put(path+"/1",headers=a,json=dict(data,wallet_id=2))).status_code==200
    assert (await client.put(path+"/2",headers=a,json=data)).status_code==200
    assert not (await client.delete(path+"/1",headers=a)).json()["valid"]
    assert (await client.delete(path+"/2",headers=a)).json()["valid"]
    assert not (await client.delete(path+"/2",headers=a)).json()["valid"]
    assert (await client.put(path+"/3",headers=a,json=data)).status_code==200
    with get_connection() as db:
        db.execute("UPDATE bot_drafts SET expires_at=now()-interval '1 second'")
    assert (await client.get(path,headers=a)).json() is None
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM bot_drafts").fetchone()[0]==0


def test_runtime_isolation(users):
    with get_connection() as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
            pytest.skip("Optional runtime role")
        db.execute("SET LOCAL ROLE finops_runtime")
        db.execute("SELECT set_config('finops.user_id',%s,true)",(str(users[0]["id"]),))
        for _ in range(2):
            db.execute("""INSERT INTO bot_drafts(user_id,draft_key,body) VALUES(%s,1,'{}')
                          ON CONFLICT (user_id) DO UPDATE SET body=excluded.body
                          WHERE bot_drafts.draft_key=excluded.draft_key""",(users[0]["id"],))
        assert db.execute("SELECT count(*) FROM bot_drafts").fetchone()[0]==1
        db.execute("SELECT set_config('finops.user_id',%s,true)",(str(users[1]["id"]),))
        assert db.execute("SELECT count(*) FROM bot_drafts").fetchone()[0]==0
        assert db.execute("DELETE FROM bot_drafts").rowcount==0
