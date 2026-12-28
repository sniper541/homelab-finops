"""Guided setup in private chats. Keep only the current step for five minutes."""
import asyncio
import re
import secrets
import time

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ConversationHandler

STATE = "onboarding"
END = ConversationHandler.END
KINDS = {"cash":"Наличные","card":"Карта","savings":"Накопительный","deposit":"Вклад",
         "electronic":"Электронный","custom":"Другой"}
ZONES = {"Калининград":"Europe/Kaliningrad","Москва":"Europe/Moscow","Самара":"Europe/Samara",
         "Екатеринбург":"Asia/Yekaterinburg","Омск":"Asia/Omsk","Новосибирск":"Asia/Novosibirsk",
         "Иркутск":"Asia/Irkutsk","Якутск":"Asia/Yakutsk","Владивосток":"Asia/Vladivostok",
         "Магадан":"Asia/Magadan","Камчатка":"Asia/Kamchatka","UTC":"UTC"}


def expire(data, token):
    if data.get(STATE,{}).get("token")==token:
        data.pop(STATE,None)


async def setup(update, context, request, ack, parse, menu):
    uid, msg, query = update.effective_user.id, update.effective_message, update.callback_query
    if query:
        await ack(query)
    state = context.user_data.get(STATE)
    if (query and query.data=="setup") or (not query and msg.text.partition(" ")[0].partition("@")[0]=="/setup"):
        state = context.user_data[STATE] = {}
        action,arg = "home",None
    elif not state or time.monotonic()>=state["expires"]:
        await msg.reply_text("Настройка закрыта. Начните заново через /setup.")
        return END
    elif query:
        if query.data not in state["buttons"]:
            await msg.reply_text("Кнопка устарела. Используйте последний экран или /setup.")
            return STATE
        action,arg = state["buttons"][query.data]
    elif msg.text.partition(" ")[0].partition("@")[0]=="/cancel":
        action,arg = "close",None
    elif state.get("input"):
        action,arg = state["input"], msg.text.strip()
    else:
        await msg.reply_text("Выберите кнопку или отправьте /cancel.")
        return STATE

    token = state["token"] = secrets.token_hex(8)
    state.update(buttons={},expires=time.monotonic()+300,input=None)
    asyncio.get_running_loop().call_later(301,expire,context.user_data,token)

    def btn(title,event,value=None):
        key = f"init:{token}:{event}:{len(state['buttons'])}"
        state["buttons"][key] = event,value
        return InlineKeyboardButton(title,callback_data=key)

    async def show(text,rows):
        rows.append([btn("Закрыть","close")])
        await msg.reply_text(text,reply_markup=InlineKeyboardMarkup(rows),protect_content=True,
                             disable_web_page_preview=True)
        return STATE

    async def finish(text):
        context.user_data.pop(STATE,None)
        await msg.reply_text(text,reply_markup=menu(),protect_content=True)
        return END

    try:
        if action=="close":
            return await finish("Настройка закрыта.")
        if action=="home":
            return await show("Начало работы · операции в RUB\nНастройте счёт и категории. "
                              "Часовой пояс определяет границы отчётов.",[
                [btn("Создать счёт","wallet")],
                [btn("Создать «Наличные» · 0 RUB","cash")],
                [btn("Добавить стандартные категории","defaults")],
                [btn("Часовой пояс","zone")]])
        if action=="defaults":
            context.user_data.pop(STATE,None)
            result = await request("POST","/categories/defaults",telegram_id=uid)
            return await finish(f"Добавлено категорий · {result['added']}. При наличии счёта попробуйте «500 продукты».")
        if action=="zone":
            current = await request("GET","/timezone",telegram_id=uid)
            state["version"] = current["version"]
            keys = [btn(name,"select",zone) for name,zone in ZONES.items()]
            return await show(f"Сейчас · {current['timezone']}\nВыберите часовой пояс.",
                              [keys[i:i+2] for i in range(0,len(keys),2)]+[[btn("Другой город","manual")]])
        if action=="manual":
            state["input"] = "select"
            return await show("Введите идентификатор IANA, например Europe/Berlin.",[])
        if action=="select":
            if len(arg)>64 or not re.fullmatch(r"UTC|[A-Za-z]+/[A-Za-z0-9_+/-]+",arg):
                state["input"] = "select"
                return await show("Проверьте название. Пример · Europe/Berlin",[])
            return await show(f"Применить {arg} для отчётов в боте и Web?\n"
                              "У существующих расписаний останется прежний пояс.",[[btn("Применить","apply",arg)]])
        if action=="apply":
            context.user_data.pop(STATE,None)
            await request("PUT","/timezone",telegram_id=uid,json=dict(timezone=arg,version=state["version"]))
            return await finish(f"Часовой пояс сохранён · {arg}. Продолжить /setup.")
        if action=="wallet":
            keys = [btn(name,"kind",kind) for kind,name in KINDS.items()]
            return await show("Выберите тип счёта в RUB.",[keys[i:i+2] for i in range(0,len(keys),2)])
        if action=="kind":
            state.update(kind=arg,input="name")
            return await show("Введите название счёта. Не указывайте номер карты или реквизиты.",[])
        if action=="name":
            if not 1<=len(arg)<=100 or any(ord(c)<32 for c in arg):
                state["input"]="name"
                return await show("Введите от 1 до 100 символов в одну строку.",[])
            state.update(name=arg,input="balance")
            return await show("Укажите стартовый остаток в RUB, например 0 или 1 200,50. "
                              "Для задолженности используйте минус.",[])
        if action=="balance":
            try:
                amount = "0.00" if re.fullmatch(r"0([.,]0{1,2})?",arg) else (
                    "-"+parse(arg[1:]) if arg.startswith("-") else parse(arg))
            except ValueError:
                state["input"]="balance"
                return await show("Проверьте сумму. Пример · 1250,50 или 0.",[])
            wallet = dict(kind=state["kind"],name=state["name"],opening_balance=amount,currency="RUB")
            return await show(f"Создать счёт «{wallet['name']}»?\n{KINDS[wallet['kind']]} · {amount} RUB\n"
                              "Начальный остаток не входит в доходы и расходы.",[[btn("Подтвердить","save",wallet)]])
        if action in ("cash","save"):
            context.user_data.pop(STATE,None)
            wallet = arg or dict(kind="cash",name="Наличные",opening_balance="0.00",currency="RUB")
            await request("POST","/wallets",telegram_id=uid,update_id=update.update_id,json=wallet)
            return await finish("Счёт создан. Остатки /balance, настройка категорий /setup.")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code==409:
            return await finish("Настройки изменились или название уже занято. Проверьте /balance и /setup.")
        if exc.response.status_code==422:
            return await finish("Проверьте введённое значение и повторите /setup.")
    except (httpx.HTTPError,RuntimeError,KeyError):
        pass
    return await finish("Нет подтверждения от сервера. Перед повтором проверьте /balance и /setup.")
