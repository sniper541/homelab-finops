import pytest

from app.database import get_connection

pytestmark = pytest.mark.anyio


async def test_history_restore(client, users, issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    cat = (await client.post("/categories", headers=a, json={"name":"Market", "type":"expense"})).json()
    created = []
    for label in ["A%_B", "Groceries", "Coffee"]:
        r = await client.post("/transactions", headers=a,
                              json={"category_id":cat["id"], "amount":"10.15", "description":label})
        created.append(r.json()["id"])
    path = "/transactions/" + str(created[1])

    async def items(**params):
        return (await client.post("/transactions/search", headers=a, json=params)).json()

    assert [t["id"] for t in await items(limit=1, offset=1)] == [created[1]]
    assert len(await items(search="MARKET",kind="expense")) == 3
    assert len(await items(search="%_")) == 1
    assert await items(search="coffee",kind="income") == []
    assert (await client.delete(path,headers=b)).status_code == 404
    assert (await client.delete(path+"?version=9",headers=a)).status_code == 409
    assert (await client.post(path+"/trash?version=1")).status_code == 401
    assert (await client.post(path+"/trash?version=1",headers=b)).status_code == 404
    assert (await client.post(path+"/trash?version=1",headers=a)).json()["version"] == 2
    assert len(await items()) == 2
    assert (await client.get("/reports/summary",headers=a)).json()["expense"] == 20.30
    trash = await items(deleted=True)
    assert len(trash) == 1 and trash[0]["id"] == created[1]
    assert trash[0]["deleted_at"] and trash[0]["version"] == 2
    assert trash[0]["amount_text"] == "10.15"
    assert (await client.get("/transactions?deleted=true",headers=b)).json() == []
    assert (await client.post(path+"/restore?version=2")).status_code == 401
    assert (await client.post(path+"/restore?version=2",headers=b)).status_code == 404
    assert (await client.post(path+"/restore?version=1",headers=a)).status_code == 409
    assert (await client.post(path+"/restore?version=2",headers=a)).json()["version"] == 3
    assert (await client.post(path+"/restore?version=2",headers=a)).status_code == 409
    assert (await client.delete(path,headers=a)).status_code == 409
    assert (await client.get("/reports/summary",headers=a)).json()["expense"] == 30.45
    assert await items(deleted=True) == []
    assert len(await items()) == 3
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM transactions WHERE user_id=%s",
                          (users[0]["id"],)).fetchone()[0] == 3


@pytest.mark.parametrize("params", [{"offset":-1},{"search":"x"*101},{"limit":501},{"search":"\x00"}])
async def test_history_bounds(client, users, issue_token, params):
    headers = {"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    assert (await client.post("/transactions/search",headers=headers,json=params)).status_code == 400
