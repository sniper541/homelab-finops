"""Private, paged category editor. Only buttons from the current view are actionable."""
import asyncio
import secrets
import time

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ConversationHandler

GROUPS = [
    ("Еда", "🍎 🍕 ☕ 🍰 🥗 🍱 🥐 🛒"),
    ("Дом и семья", "🏠 🛋️ 🔧 💡 🐾 🧸 🧹 🌿"),
    ("Транспорт", "🚕 🚇 🚲 🚗 ✈️ 🚆 ⛽ 🚌"),
    ("Работа и деньги", "💼 💵 💳 💰 📈 🏦 🎁 🪙"),
    ("Отдых и здоровье", "🎬 🎵 📚 🎮 💊 🏋️ 🏖️ 🩺"),
]
COLORS = [("🟢 Зелёный","#18765A"), ("🔵 Синий","#2563EB"), ("🟣 Фиолетовый","#7C3AED"),
          ("🟠 Оранжевый","#EA580C"), ("🔴 Красный","#DC2626"), ("🟡 Жёлтый","#CA8A04")]
STATE = "catalog"
END = ConversationHandler.END


def clear(user_data, token):
    if user_data.get(STATE, {}).get("token") == token:
        user_data.pop(STATE)


async def editor(update, context, request, acknowledge, menu):
    query = update.callback_query
    msg = update.effective_message
    uid = update.effective_user.id
    if query:
        await acknowledge(query)
    state = context.user_data.get(STATE)
    if (query and query.data == "categories") or (not query and msg.text.startswith("/categories")):
        state = context.user_data[STATE] = {"expires":time.monotonic()+600}
        action, value = "home", None
    elif not state or time.monotonic() >= state["expires"]:
        context.user_data.pop(STATE,None)
        await msg.reply_text("Сеанс завершён. Откройте /categories.")
        return END
    elif query:
        if query.data not in state["buttons"]:
            await msg.reply_text("Кнопка устарела. Используйте последний список или /categories.")
            return STATE
        action, value = state["buttons"][query.data]
    elif state.get("input"):
        action, value = state["input"], msg.text.strip()
        if not 1 <= len(value) <= 100 or any(ord(c)<32 for c in value):
            await msg.reply_text("Введите от 1 до 100 символов в одну строку.")
            return STATE
    else:
        await msg.reply_text("Выберите кнопку или отправьте /cancel.")
        return STATE
    state.pop("input",None)
    token = state["token"] = secrets.token_hex(8)
    state["buttons"] = {}
    asyncio.get_running_loop().call_later(max(0,state["expires"]-time.monotonic()),clear,context.user_data,token)

    def button(label, event, arg=None):
        key = f"cat:{token}:{event}:{len(state['buttons'])}"
        state["buttons"][key] = (event,arg)
        return InlineKeyboardButton(label,callback_data=key)

    async def show(text, rows):
        rows.append([button("Закрыть","close")])
        await msg.reply_text(text,reply_markup=InlineKeyboardMarkup(rows),
                             protect_content=True,disable_web_page_preview=True)
        return STATE

    async def finish(text):
        context.user_data.pop(STATE,None)
        await msg.reply_text(text,reply_markup=menu(),protect_content=True)
        return END

    try:
        if action == "close":
            return await finish("Категории закрыты.")
        if action == "home":
            return await show("Категории · выберите раздел",[
                [button("Расходы","expense"),button("Доходы","income")]])
        if action in ("expense","income"):
            state.update(kind=action,archived=False)
            action,value = "list",0
        if action == "toggle":
            state["archived"] = not state["archived"]
            action,value = "list",0
        if action == "list":
            archived = state["archived"]
            cats = await request("GET","/categories",telegram_id=uid,
                                 params={"type":state["kind"],"archived":archived})
            rows = []
            if not archived:
                rows.append([button("＋ Создать категорию","new")])
            for c in cats[value:value+8]:
                prefix = "↳ " if c["parent_id"] else ""
                rows.append([button(f"{prefix}{c['icon'] or '📁'} {c['name'][:45]}","item",c)])
            nav = [button(label,"list",pos) for label,pos in (("←",value-8),("→",value+8))
                   if 0 <= pos < len(cats)]
            if nav:
                rows.append(nav)
            rows.append([button("Активные" if archived else "Архив","toggle"),button("Разделы","home")])
            title = "Расходы" if state["kind"]=="expense" else "Доходы"
            return await show(f"{title} · {'архив' if archived else 'активные'} · {len(cats)}",rows)
        if action == "item":
            state["item"] = value
            rows = [[button("Восстановить","restore")]] if state["archived"] else [
                [button("Переименовать","rename"),button("Значок и цвет","style")],
                [button("В архив","archive")]]
            if not state["archived"] and not value["parent_id"]:
                rows.append([button("Создать подкатегорию","child")])
            rows.append([button("К списку","list",0)])
            return await show(f"{value['icon'] or '📁'} {value['name']}",rows)
        item = state.get("item",{})
        if action in ("new","child","rename"):
            state["mode"] = "rename" if action=="rename" else "create"
            state["body"] = {"parent_id":item["id"]} if action=="child" else {}
            state["input"] = "name"
            return await show("Введите название в одну строку.",[])
        if action == "name":
            state["body"]["name"] = value
            action = "preview" if state["mode"]=="rename" else "icons"
            value = 0
        if action == "style":
            state.update(mode="style",body={})
            action,value = "icons",0
        if action == "icons":
            group,icons = GROUPS[value]
            keys = [button(icon,"icon",icon) for icon in icons.split()]
            rows = [keys[:4],keys[4:],[button("←","icons",(value-1)%len(GROUPS)),
                                      button("→","icons",(value+1)%len(GROUPS))]]
            return await show(f"Выберите значок · {group} · {value+1}/{len(GROUPS)}",rows)
        if action == "icon":
            state["body"]["icon"] = value
            keys = [button(label,"color",color) for label,color in COLORS]
            return await show("Выберите цвет",[keys[i:i+2] for i in range(0,len(keys),2)])
        if action == "color":
            state["body"]["color"] = value
            action = "preview"
        if action in ("archive","restore"):
            state.update(mode=action,body={})
            action = "preview"
        body,mode = state["body"],state["mode"]
        if action == "preview":
            title = {"archive":"Перенести в архив","restore":"Восстановить","rename":"Переименовать",
                     "style":"Изменить оформление","create":"Создать"}[mode]
            row = {**({} if mode=="create" else item),**body}
            parent = f"\nВ разделе «{item['name']}»" if body.get("parent_id") else ""
            color = next((label for label,code in COLORS if code==row.get("color")),"")
            return await show(f"{title}?\n{row.get('icon') or '📁'} {row['name']}{parent}\n{color}",
                              [[button("Подтвердить","save")]])
        if action == "save":
            context.user_data.pop(STATE,None)
            if mode=="create":
                await request("POST","/categories",telegram_id=uid,json=dict(body,type=state["kind"]))
            else:
                path = f"/categories/{item['id']}"
                if mode in ("archive","restore"):
                    await request("DELETE" if mode=="archive" else "POST",
                                  path if mode=="archive" else path+"/restore",
                                  params={"version":item["version"]},telegram_id=uid)
                else:
                    await request("PATCH",path,json=dict(body,version=item["version"]),telegram_id=uid)
            return await finish("Готово. Проверить список /categories.")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (404,409,422):
            return await finish("Проверьте название, подкатегории и актуальность списка через /categories.")
    except (httpx.HTTPError, RuntimeError, KeyError):
        pass
    return await finish("Нет подтверждения от сервера. Сначала сверьте /categories.")
