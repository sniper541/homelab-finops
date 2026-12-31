"""Short-lived, owner-bound history buttons for private Telegram chats."""
import asyncio
import secrets
import time
from datetime import datetime

import httpx
from money import money_text
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ConversationHandler

EDIT = "history_amount"
END = ConversationHandler.END


def expire(data, token):
    if data.get("history",{}).get("token")==token:
        data.pop("history")


def label(row):
    sign = "+" if row["category"]["type"]=="income" else "−"
    return f"{sign}{money_text(row['amount_text'], row['currency'])} · {row['category']['name']}"


async def browse(update, context, request, ack, parse, menu, show_screen, home_button):
    uid, msg, query = update.effective_user.id, update.effective_message, update.callback_query
    if query:
        await ack(query)
    state = context.user_data.get("history")
    action, arg = "list", 0
    if (query and query.data=="transactions") or (not query and msg.text.startswith("/history")):
        filters = {}
        if not query and context.args:
            try:
                first,last = [datetime.strptime(s,"%d.%m.%Y").date() for s in context.args]
                if not 1900<=first.year<=last.year<=9998 or first>last:
                    raise ValueError
            except ValueError:
                await msg.reply_text("Пример периода включительно /history 01.01.2024 31.01.2024")
                return END
            filters.update(start=first.isoformat(),end=last.isoformat())
        state = context.user_data["history"] = dict(filters=filters)
    elif not state or time.monotonic()>=state["expires"]:
        await show_screen(update, "Откройте свежую историю /history.", menu(), edit=False)
        return END
    elif query:
        if query.data not in state["buttons"]:
            await show_screen(update, "Кнопка устарела. Обновите /history.", edit=False)
            return END
        action,arg = state["buttons"][query.data]
    elif state.get("editing"):
        try:
            arg = parse(msg.text)
        except ValueError:
            await msg.reply_text("Укажите положительную сумму или /cancel.")
            return EDIT
        action = "amount"
    else:
        return END

    token = state["token"] = secrets.token_hex(8)
    state.update(buttons={},expires=time.monotonic()+300,editing=False)
    asyncio.get_running_loop().call_later(301,expire,context.user_data,token)

    def btn(text,event,value=None):
        key = f"hist:{token}:{event}:{len(state['buttons'])}"
        state["buttons"][key] = event,value
        return InlineKeyboardButton(text,callback_data=key)

    async def show(text,keys):
        await show_screen(update, text, InlineKeyboardMarkup(keys + [[home_button()]]))
        return END

    f = state["filters"]
    try:
        if action=="reset":
            f.clear()
            action,arg = "list",0
        if action=="period":
            dates = await request("GET","/reports/period",telegram_id=uid,
                                  params={"period":"day" if arg=="yesterday" else arg,
                                          "previous":arg=="yesterday"})
            f.update(start=dates["start"],end=dates["end"])
            action,arg = "list",0
        if action=="filter":
            key,value = arg
            f[key] = value
            action,arg = "list",0
        if action=="list":
            state["offset"] = arg
            rows = await request("POST","/transactions/search",telegram_id=uid,
                                 json=dict(f,offset=arg,limit=7))
            keys = [[btn(f"{r['local_time'][5:10]} · {label(r)[:48]}","open",r)] for r in rows[:6]]
            nav = []
            if arg:
                nav.append(btn("←","list",arg-6))
            if len(rows)>6:
                nav.append(btn("→","list",arg+6))
            if nav:
                keys.append(nav)
            keys.extend([[btn("Сегодня","period","day"),btn("Вчера","period","yesterday")],
                         [btn("Неделя","period","week"),btn("Месяц","period","month")],
                         [btn("Доходы","filter",("kind","income")),btn("Расходы","filter",("kind","expense"))],
                         [btn("Корзина","filter",("deleted",True)),btn("Сбросить","reset")]])
            title = "Корзина" if f.get("deleted") else "История"
            if f.get("start"):
                title += f"\n{f['start']} — {f['end']}"
            if f.get("kind"):
                title += " · доходы" if f["kind"]=="income" else " · расходы"
            if f.get("category_id"):
                title += " · по категории"
            if f.get("wallet_id"):
                title += " · по счёту"
            title += f"\nСтраница {arg//6+1}" if rows else "\nНет операций"
            return await show(title+"\nДля своих дат /history 01.01.2024 31.01.2024",keys)

        if action=="open":
            state["row"] = arg
        row = state["row"]
        back = [btn("К списку","list",state["offset"])]
        detail = (f"{label(row)}\n{row['wallet_name'] or 'Без счёта'}\n"
                  f"{row['local_time']} · {row['timezone']}\n{(row['description'] or '')[:500]}")
        if action=="open":
            keys = [[btn("Эта категория","filter",("category_id",row["category"]["id"]))]]
            if row["wallet_id"]:
                keys[0].append(btn("Этот счёт","filter",("wallet_id",row["wallet_id"])))
            if row["deleted_at"]:
                keys.append([btn("Восстановить","restore")])
            else:
                if row["wallet_id"] and row["currency"]:
                    keys.append([btn("Изменить сумму","edit")])
                keys.append([btn("В корзину","trash")])
            return await show(detail,keys+[back])
        if action=="edit":
            state["editing"] = True
            await show_screen(update, f"Введите новую сумму в {row['currency']} или /cancel.")
            return EDIT
        if action in ("trash","restore","amount"):
            title = {"trash":"Перенести в корзину?","restore":"Восстановить?",
                     "amount":f"Новая сумма · {arg} {row['currency']}. Сохранить?"}[action]
            return await show(detail+"\n\n"+title,[[btn("Подтвердить","confirm",(action,arg))],back])
        if action=="confirm":
            context.user_data.pop("history",None)
            mode,value = arg
            if mode=="amount":
                payload = dict(wallet_id=row["wallet_id"],category_id=row["category"]["id"],
                               type=row["category"]["type"],description=row["description"],
                               occurred_at=row["occurred_at"],amount=value,version=row["version"])
                await request("PUT",f"/entries/{row['id']}",telegram_id=uid,update_id=update.update_id,json=payload)
            else:
                await request("POST",f"/transactions/{row['id']}/{mode}",telegram_id=uid,
                              params={"version":row["version"]})
            await show_screen(update, "Готово. Проверить /history.", menu(), edit=False)
            return END
    except (httpx.HTTPError,RuntimeError,KeyError,ValueError):
        await show_screen(update, "Обновите /history и проверьте состояние операции перед повтором.", menu(), edit=False)
    return END
