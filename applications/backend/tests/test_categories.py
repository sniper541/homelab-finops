import pytest

pytestmark=pytest.mark.anyio


async def test_groups_and_defaults(client,users,issue_token):
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path="/categories"
    async def create(h,name,**extra):
        return await client.post(path,headers=h,json={"type":"expense","name":name,**extra})
    one=(await create(a,"Home",icon="🏠",color="#112233",sort_order=-2)).json()
    assert one["color"]=="#112233"
    assert (await create(a,"Home")).status_code==409
    assert (await create(b,"Other",parent_id=one["id"])).status_code==404
    assert (await create(a,"Other",type="income",parent_id=one["id"])).status_code==404
    child=(await create(a,"Rent",parent_id=one["id"])).json()
    assert (await create(a,"Nested",parent_id=child["id"])).status_code==409
    parent=path+"/"+str(one["id"])
    url=path+"/"+str(child["id"])
    assert (await client.delete(parent,headers=a)).status_code==409
    assert (await client.patch(parent,headers=a,json={"parent_id":child["id"]})).status_code==409
    updated=await client.patch(url,headers=a,json={"parent_id":None,"version":child["version"],"sort_order":-3})
    assert updated.json()["parent_id"] is None
    assert (await client.patch(url,headers=a,json={"version":child["version"],"name":"x"})).status_code==409
    assert (await client.get(path,headers=a)).json()[0]["id"]==child["id"]
    assert (await client.delete(parent,headers=a)).status_code==200
    assert (await client.get(path+"?archived=true",headers=a)).json()[0]["name"]=="Home"
    assert (await client.post(parent+"/restore",headers=b)).status_code==404
    assert (await client.post(parent+"/restore",headers=a)).status_code==200
    for expected in [34,0]:
        assert (await client.post(path+"/defaults",headers=a)).json()["added"]==expected
    assert (await client.get(path,headers=b)).json()==[]
    service=issue_token(azp="finops-bot",resource_access={"finops-api":{"roles":["telegram-bot"]}})
    bot={"Authorization":"Bearer "+service,"X-Telegram-User-ID":"10101"}
    assert (await client.get("/bot/categories",headers=bot)).json()==(await client.get(path,headers=a)).json()
