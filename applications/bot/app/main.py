import os
import secrets
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone
from zoneinfo import ZoneInfo
import re
from decimal import Decimal
from money import money_text

import httpx
from observability import FAILURES, REMINDERS, REMINDER_DURATION, event, serve_metrics
from service_auth import authorization
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MaybeInaccessibleMessage, Message, Update, WebAppInfo
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    TypeHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from throttle import FloodGuard
import onboarding
import catalog
import journal
import asyncio
import logging
from uuid import NAMESPACE_URL, uuid5
from gateway import BOT_ID, ORIGIN, serve

API_URL = os.getenv("FINOPS_API_URL", "https://api.sniper541.com")
WEB_URL = "https://app.sniper541.com"

AMOUNT, CATEGORY, DESCRIPTION, WALLET, CONFIRM, RATE = range(6)


async def private_chat_only(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Run before every command, conversation step and callback."""
    chat, user = update.effective_chat, update.effective_user
    if (chat is None or chat.type != "private" or user is None
            or user.is_bot or chat.id != user.id
            or (update.message is None and update.callback_query is None)):
        raise ApplicationHandlerStop


def parse_amount(text: str) -> str:
    """Return an exact NUMERIC(14,2) value without accepting exponents or rounding."""
    value = text.strip().replace("\u00a0", " ").replace("\u202f", " ")
    if not re.fullmatch(r"(?:[0-9]{1,12}|[0-9]{1,3}(?: [0-9]{3}){1,3})(?:[.,][0-9]{1,2})?", value):
        raise ValueError("Invalid amount")
    amount = Decimal(value.replace(" ", "").replace(",", "."))
    if amount <= 0:
        raise ValueError("Invalid amount")
    return format(amount, ".2f")


def home_button():
    return InlineKeyboardButton("⌂ Главное меню", callback_data="nav:home")


def main_menu():
    cabinet = InlineKeyboardButton("Открыть кабинет", url=f"{WEB_URL}/")
    if os.getenv("FINOPS_MINIAPP") == "enabled":
        cabinet = InlineKeyboardButton("Открыть кабинет", web_app=WebAppInfo(f"{WEB_URL}/miniapp"))
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💸 Расход", callback_data="add_expense")],
        [InlineKeyboardButton("🕘 История", callback_data="transactions"),
         InlineKeyboardButton("👛 Счета", callback_data="balance:0")],
        [cabinet, InlineKeyboardButton("Ещё", callback_data="nav:more")],
    ])


def more_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Доход", callback_data="add_income"),
         InlineKeyboardButton("Перевод", callback_data="transfer")],
        [InlineKeyboardButton("Статистика", callback_data="period:month"),
         InlineKeyboardButton("Продолжить ввод", callback_data="nav:resume")],
        [InlineKeyboardButton("Планы", callback_data="plans"),
         InlineKeyboardButton("Подписки и лимиты", callback_data="reminders:0")],
        [InlineKeyboardButton("Категории", callback_data="categories"),
         InlineKeyboardButton("Настройки", callback_data="settings")],
        [InlineKeyboardButton("Начало работы", callback_data="setup"),
         InlineKeyboardButton("Помощь", callback_data="help")],
        [home_button()],
    ])


async def show_screen(update, text, markup=None, *, edit=True):
    message = update.effective_message
    inaccessible = isinstance(message, MaybeInaccessibleMessage) and not message.is_accessible
    if edit and update.callback_query and isinstance(message, Message) and not inaccessible and message.has_protected_content:
        try:
            await update.callback_query.edit_message_text(
                text=text, reply_markup=markup, disable_web_page_preview=True,
            )
            return
        except BadRequest as exc:
            reason = str(exc).casefold()
            if reason == "message is not modified":
                return
            if reason not in ("message to edit not found", "message can't be edited"):
                raise
    options = dict(reply_markup=markup, protect_content=True, disable_web_page_preview=True)
    if message is None or inaccessible:
        await update.get_bot().send_message(update.effective_chat.id, text, **options)
    else:
        await message.reply_text(text, **options)


async def api_request(method: str, path: str, *, telegram_id: int | None = None, update_id=None, **kwargs):
    headers = {"Authorization": await authorization()}
    if telegram_id is not None:
        headers["X-Telegram-User-ID"] = str(telegram_id)
    if update_id is not None:
        headers["Idempotency-Key"] = str(uuid5(NAMESPACE_URL, f"telegram:{BOT_ID}:{update_id}"))
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        response = await client.request(
            method,
            f"{API_URL}/bot{path}",
            headers=headers,
            **kwargs,
        )
        if response.is_error:
            request_id = response.headers.get("x-request-id", "")
            if re.fullmatch(r"[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}", request_id):
                event("finops_api_rejected", request_id=request_id, status=response.status_code)
        response.raise_for_status()
        return None if response.status_code == 204 else response.json()


async def get_or_create_user(telegram_user):
    return await api_request(
        "POST",
        "/users/register",
        telegram_id=telegram_user.id,
        json={
            "telegram_username": telegram_user.username,
            "first_name": telegram_user.first_name,
        },
    )


async def link_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Never call get_or_create_user here. A new row would block the link.
    await private_chat_only(update, context)
    msg = update.message
    command = msg.text.split()[0].split("@")[0].lower()
    action = {"/link": "start", "/linkaccept": "accept", "/linkconfirm": "confirm",
              "/linkcancel": "cancel"}[command]
    if getattr(msg, "forward_origin", None) or getattr(msg, "via_bot", None):
        await msg.reply_text("Пересланные команды привязки запрещены.")
        return
    args = context.args or []
    data = {}
    if action in ("accept", "confirm"):
        if len(args) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{32}", args[0]):
            await msg.reply_text("После команды вставьте один код из своего кабинета FinOps.")
            return
        data["code"] = args[0]
    elif args:
        await msg.reply_text("Для этой команды код не нужен.")
        return
    try:
        result = await api_request("POST", "/link/" + action, telegram_id=update.effective_user.id, json=data)
        if action in ("start", "accept"):
            code = result["code"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{32}", code):
                raise ValueError()
            instruction = ("Введите код в своём кабинете app.sniper541.com. Затем отправьте сюда "
                           "/linkconfirm и ответный код. Для отмены — /linkcancel."
                           if action == "start" else "Введите ответный код в своём кабинете app.sniper541.com.")
            text = ("Привязка даёт доступ ко всем финансам. Не передавайте код другим людям. "
                    "На оба шага есть 3 минуты с начала привязки.\n" + instruction + "\n" + code)
        elif action == "confirm" and result.get("linked") is True:
            text = "Профиль связан. Обновите кабинет и проверьте привязку через /settings."
        elif action == "cancel" and result.get("linked") is False:
            text = "Запрос отменён. Уже действующие связи сохранены."
        else:
            raise ValueError()
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        text = ("Привязка недоступна. Проверьте /settings и срок кода. "
                "Два существующих профиля объединить нельзя.")
    await msg.reply_text(text, protect_content=True, disable_web_page_preview=True)


async def recover_password(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await private_chat_only(update, context)
    try:
        result = await api_request("POST", "/password-recovery", telegram_id=update.effective_user.id)
    except httpx.HTTPError:
        await show_screen(update, "Восстановление пароля временно недоступно. Попробуйте позже.")
        return
    if not result["token"]:
        await show_screen(update, "Для этого Telegram недоступен сброс пароля FinOps. Если профиль создавался через Telegram, выберите «Войти через Telegram» на сайте.")
        return
    button = InlineKeyboardButton("Задать новый пароль", url=f"{WEB_URL}/#recover={result['token']}")
    await show_screen(update, "Ссылка для сброса пароля действует 10 минут.", InlineKeyboardMarkup([[button]]))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if getattr(context, "args", None) == ["recovery"]:
        await recover_password(update, context)
        return
    if getattr(context, "args", None) == ["connect"]:
        await update.message.reply_text(
            "Новый профиль не создан. Откройте раздел привязки в своём кабинете FinOps "
            "и отправьте сюда команду /linkaccept с кодом. Чужие коды не используйте.",
            protect_content=True,
        )
        return
    try:
        user = await get_or_create_user(update.effective_user)
        context.user_data["user_id"] = user["id"]

        await menu(update, context, register=False)
    except TelegramError:
        raise
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 429:
            await update.message.reply_text("Слишком много запросов на регистрацию. Повторите /start позже.")
        else:
            await update.message.reply_text("Регистрация недоступна. Попробуйте позже.")
    except Exception:
        await update.message.reply_text(
            "Не удалось подключиться к FinOps API. Попробуй позже."
        )


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, register=True):
    if update.callback_query:
        await acknowledge(update.callback_query)
    lines = ["FinOps · Текущий месяц", "💸 Введите 500 или 500 бензин. Доход — со знаком +."]
    try:
        if register and not update.callback_query:
            user = await get_or_create_user(update.effective_user)
            context.user_data["user_id"] = user["id"]
        report = await api_request("GET", "/reports/period", telegram_id=update.effective_user.id,
                                   params={"period": "month"})
        lines.extend(
            f"Доходы {money_text(row['income'], row['currency'])} · Расходы {money_text(row['expense'], row['currency'])}"
            for row in report["totals"]
        )
        if not report["totals"]:
            lines.append("В этом месяце пока нет операций.")
    except (httpx.HTTPError, RuntimeError, KeyError):
        lines.append("Итоги временно недоступны. Действия по-прежнему доступны.")
    await show_screen(update, "\n".join(lines), main_menu())


async def more(update, context):
    await acknowledge(update.callback_query)
    await show_screen(update, "Ещё · FinOps", more_menu())


async def ensure_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "user_id" not in context.user_data:
        user = await get_or_create_user(update.effective_user)
        context.user_data["user_id"] = user["id"]

    return update.effective_user.id


async def acknowledge(query):
    # A stale callback ID or a slow Telegram acknowledgement must not block the action.
    try:
        await asyncio.wait_for(query.answer(), timeout=3)
    except (asyncio.TimeoutError, TelegramError) as exc:
        print("Callback acknowledgement skipped", type(exc).__name__, flush=True)


async def begin_transaction(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    if query:
        await acknowledge(query)
        income = query.data == "add_income"
    else:
        income = update.message.text.split()[0].split("@")[0].lower() == "/income"
    try:
        await ensure_user(update, context)
    except (httpx.HTTPError, RuntimeError, KeyError):
        await show_screen(update, "Не удалось начать ввод. Повторите позже.", main_menu())
        return ConversationHandler.END
    context.user_data["transaction_type"] = "income" if income else "expense"
    prompt = ("Введите сумму дохода. Для вчерашней даты: 500 вчера." if income else
              "💸 Введите сумму или сумму с категорией: 500 или 500 бензин.")
    await show_screen(update, prompt+" Отмена /cancel.", None)

    return AMOUNT


def parse_quick(text):
    text = text.strip().replace("\u00a0", " ").replace("\u202f", " ")
    match = re.fullmatch(r"([+-]?)([0-9][0-9 ]*(?:[.,][0-9]+)?)(?: +([^\d\s.,+-].*))?", text)
    if not match:
        raise ValueError
    sign, raw, name = match.groups()
    words = (name or "").casefold().split()
    yesterday = bool(words and words[-1] == "вчера")
    if yesterday:
        words.pop()
    return "income" if sign == "+" else "expense", parse_amount(raw), " ".join(words), yesterday


async def quick_entry(update, context):
    try:
        kind, amount, hint, yesterday = parse_quick(update.message.text)
    except ValueError:
        await update.message.reply_text("Уточните сумму. Например, 1 200,50 такси или +500 премия.")
        return ConversationHandler.END
    return await prepare(update, context, kind, amount, hint, yesterday)


async def expense_list(update, context):
    message = update.message
    lines = [(number, line) for number, line in enumerate(message.text.splitlines(), 1) if line.strip()]
    if len(lines) > 50:
        await show_screen(update, "В одном списке может быть до 50 расходов.")
        raise ApplicationHandlerStop

    items = []
    for number, line in lines:
        try:
            kind, amount, category, yesterday = parse_quick(line)
            if kind != "expense" or not category or yesterday:
                raise ValueError
        except ValueError:
            await show_screen(update, f"Строка {number}: укажите сумму и категорию, например «500 бензин». Список не записан.")
            raise ApplicationHandlerStop from None
        items.append((number, amount, category))

    uid = update.effective_user.id
    try:
        wallets = await api_request("GET", "/wallets", telegram_id=uid, params={"limit": 2})
        categories = await api_request("GET", "/categories", telegram_id=uid, params={"type": "expense"})
    except (httpx.HTTPError, RuntimeError):
        await show_screen(update, "Не удалось получить счета и категории. Список не записан.")
        raise ApplicationHandlerStop from None

    if len(wallets) != 1:
        await show_screen(update, "Для записи списка нужен один активный счёт. Список не записан.")
        raise ApplicationHandlerStop

    by_name = {}
    for category in categories:
        by_name.setdefault(category_name(category), []).append(category["id"])
    aliases = {"бензин": "fuel", "еда": "food"}
    occurred_at = (message.forward_origin or message).date.isoformat()
    entries = []
    for number, amount, name in items:
        matches = by_name.get(name) or by_name.get(aliases.get(name), [])
        if len(matches) != 1:
            await show_screen(update, f"Строка {number}: укажите точное название активной категории. Список не записан.")
            raise ApplicationHandlerStop
        entries.append(dict(type="expense", wallet_id=wallets[0]["id"], category_id=matches[0],
                            amount=amount, occurred_at=occurred_at))

    try:
        for attempt in range(2):
            try:
                result = await api_request("POST", "/entries/batch", telegram_id=uid,
                                           update_id=update.update_id, json={"entries": entries})
                break
            except httpx.TransportError:
                if attempt:
                    raise
    except (httpx.HTTPError, RuntimeError):
        await show_screen(update, "Запись списка не подтверждена. Проверьте историю перед повторной отправкой.")
    else:
        await show_screen(update, f"✅ Расходов записано: {result['count']}.")
    raise ApplicationHandlerStop


async def receive_amount(update, context):
    kind = context.user_data["transaction_type"]
    if kind == "expense":
        try:
            input_kind, amount, hint, yesterday = parse_quick(update.message.text)
            if input_kind != kind:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Введите расход, например 500 или 500 бензин. Отмена /cancel.")
            return AMOUNT
        return await prepare(update, context, kind, amount, hint, yesterday)
    value = update.message.text.strip()
    yesterday = False
    if kind != "transfer" and value.casefold().endswith(" вчера"):
        value = value.rsplit(None, 1)[0]
        yesterday = True
    try:
        amount = parse_amount(value)
    except ValueError:
        await update.message.reply_text("Введите положительное число, например 1500,50. Отмена /cancel")
        return AMOUNT
    if kind == "transfer":
        return await prepare_transfer(update, context, amount)
    return await prepare(update, context, kind, amount, yesterday=yesterday)


async def persist(update, context, draft):
    data = draft["data"].copy()
    data["kind"] = data.pop("type", "transfer")
    data["quick"] = draft.get("quick", False)
    try:
        if time.monotonic() >= draft["expires"]:
            raise ValueError
        await api_request("PUT", f"/draft/{draft['key']}", telegram_id=update.effective_user.id, json=data)
    except (httpx.HTTPError, RuntimeError, ValueError):
        context.user_data.pop("draft", None)
        await show_screen(update, "Ввод прерван. Проверьте /resume. Операция не проведена.", main_menu())
        return ConversationHandler.END
    if draft["data"].get("type") == "expense" and draft["quick"] and {"category_id", "wallet_id"} <= draft["data"].keys():
        return await save_draft(update, context, draft)
    return await advance(update, draft)


async def remove_draft(uid, key):
    try:
        result = await api_request("DELETE", f"/draft/{key}", telegram_id=uid)
        return result["valid"]
    except (httpx.HTTPError, RuntimeError, KeyError):
        return None


def wallet_choices(rows):
    return {w["id"]: f"{w['name']} · {w['currency']}" for w in rows}


async def resume(update, context):
    if update.callback_query:
        await acknowledge(update.callback_query)
    uid = update.effective_user.id
    try:
        saved = await api_request("GET", "/draft", telegram_id=uid)
        if not saved or saved["seconds"] <= 0:
            context.user_data.pop("draft", None)
            await show_screen(update, "Активных черновиков нет. Выберите действие в меню, настройте счета через /setup или введите «500 продукты».", main_menu())
            return ConversationHandler.END
        expires = time.monotonic()+saved["seconds"]
        data = saved["body"].copy()
        kind = data.pop("kind")
        quick = data.pop("quick")
        rows = await api_request("GET", "/wallets", telegram_id=uid, params={"limit":200})
        wallets = wallet_choices(rows)
        draft = dict(data=data, key=saved["draft_key"], wallet=wallets, quick=quick,
                     currencies={w["id"]: w["currency"] for w in rows},
                     nonce=secrets.token_hex(6), expires=expires, transfer=kind=="transfer")
        if kind == "expense" and quick and {"category_id", "wallet_id"} <= data.keys():
            data.pop("category_id")
        if kind != "transfer":
            cats = await api_request("GET", "/categories", telegram_id=uid, params={"type":kind})
            draft["category"] = category_choices(cats)
            data["type"] = kind
            draft["day"] = datetime.fromisoformat(data["occurred_at"]).strftime("%d.%m.%Y %H:%M %z")
        if any(not draft[f] or (t in data and data[t] not in draft[f]) for t,f,_,_ in steps(draft)):
            raise ValueError
        if kind == "transfer" and len(wallets)<2:
            raise ValueError
    except (httpx.HTTPError, RuntimeError, KeyError, ValueError):
        await show_screen(update, "Не удалось открыть черновик. Повторите /resume или /cancel.", main_menu())
        return None
    remember(context.user_data, draft, uid)
    return await advance(update, draft)


def remember(user_data, draft, uid):
    user_data["draft"] = draft
    asyncio.get_running_loop().call_later(max(0,draft["expires"]-time.monotonic())+1,
                                         expire, user_data, draft["key"], uid)


def expire(user_data, key, uid):
    if user_data.get("draft", {}).get("key") == key:
        user_data.pop("draft")
        asyncio.create_task(remove_draft(uid,key))


def category_name(category):
    return " ".join(category["name"].casefold().split())


def category_choices(cats):
    return {c["id"]: f"{c.get('icon') or '▪️'} {c['name']}" for c in cats}


async def prepare(update, context, kind, amount, hint=None, yesterday=False):
    uid = update.effective_user.id
    try:
        rows = await api_request("GET", "/wallets", telegram_id=uid, params={"limit":200})
        cats = await api_request("GET", "/categories", telegram_id=uid, params={"type":kind})
        when = datetime.now(timezone.utc)
        if yesterday:
            report = await api_request("GET", "/reports/period", telegram_id=uid, params={"period":"day"})
            day = date.fromisoformat(report["start"]) - timedelta(days=1)
            when = datetime.combine(day, clock_time(12), ZoneInfo(report["timezone"]))
    except (httpx.HTTPError, RuntimeError, KeyError, ValueError):
        await update.message.reply_text("Не удалось подготовить запись. Проверьте /start и повторите ввод.")
        return ConversationHandler.END
    wallets = wallet_choices(rows)
    if not wallets or not cats:
        await update.message.reply_text("Черновик не создан. Нужны активный счёт и категория. Откройте /setup и повторите ввод.")
        return ConversationHandler.END
    choices = category_choices(cats)
    matches = [c["id"] for c in cats if category_name(c) == hint]
    data = dict(type=kind, amount=amount, occurred_at=when.isoformat())
    if len(matches) == 1:
        data["category_id"] = matches[0]
    if len(wallets) == 1:
        data["wallet_id"] = next(iter(wallets))
    draft = dict(data=data, category=choices, wallet=wallets, quick=hint is not None,
                 currencies={w["id"]: w["currency"] for w in rows},
                 nonce=secrets.token_hex(6), key=update.update_id, expires=time.monotonic()+600,
                 day=when.strftime("%d.%m.%Y") if yesterday else "сейчас")
    remember(context.user_data, draft, update.effective_user.id)
    return await persist(update, context, draft)


async def begin_transfer(update, context):
    if update.callback_query:
        await acknowledge(update.callback_query)
    context.user_data["transaction_type"] = "transfer"
    await show_screen(update, "Введите сумму перевода в валюте счёта списания. Отмена /cancel.", None)
    return AMOUNT


async def prepare_transfer(update, context, amount):
    try:
        rows = await api_request("GET", "/wallets", telegram_id=update.effective_user.id,
                                 params={"limit":200})
    except (httpx.HTTPError, RuntimeError):
        await update.message.reply_text("Счета недоступны. Повторите /transfer позже.")
        return ConversationHandler.END
    choices = wallet_choices(rows)
    if len(choices) < 2:
        await update.message.reply_text("Для перевода нужны два активных счёта. См. /balance.")
        return ConversationHandler.END
    draft = dict(data={"amount":amount}, wallet=choices, transfer=True,
                 currencies={w["id"]: w["currency"] for w in rows},
                 nonce=secrets.token_hex(6), key=update.update_id, expires=time.monotonic()+600)
    remember(context.user_data, draft, update.effective_user.id)
    return await persist(update, context, draft)


async def commit_transfer(update, draft):
    try:
        await api_request("POST", "/transfers", telegram_id=update.effective_user.id,
                          update_id=draft["key"], json=draft["data"])
    except Exception:
        reply = "Не удалось подтвердить перевод. Сверьте /balance перед повтором."
    else:
        reply = "Перевод учтён в FinOps\n"+summary(draft)+"\nОстатки /balance"
    try:
        await show_screen(update, reply, main_menu(), edit=False)
    except TelegramError as exc:
        print("Confirmation unavailable", type(exc).__name__, flush=True)
    return ConversationHandler.END


def steps(draft):
    if draft.get("transfer"):
        return [("from_wallet","wallet","Откуда перевести",WALLET),
                ("to_wallet","wallet","Куда перевести",WALLET)]
    wallet = ("wallet_id", "wallet", "Выберите счёт", WALLET)
    category = ("category_id", "category", "Выберите категорию", CATEGORY)
    return (category, wallet) if draft["data"]["type"] == "expense" else (wallet, category)


async def advance(update, draft, page=0):
    data = draft["data"]
    nonce = draft["nonce"]
    for target, field, title, state in steps(draft):
        if target in data:
            continue
        options = [(i,name) for i,name in draft[field].items() if i != data.get("from_wallet")]
        page_size = 8 if field == "category" else 12
        keys = [InlineKeyboardButton(name, callback_data=f"{field}:{nonce}:{i}")
                for i, name in options[page:page+page_size]]
        columns = 2 if field == "category" else 1
        buttons = [keys[i:i+columns] for i in range(0, len(keys), columns)]
        nav = [InlineKeyboardButton(label, callback_data=f"page:{nonce}:{pos}")
               for pos,label in [(page-page_size,"←"),(page+page_size,"→")] if 0 <= pos < len(options)]
        if nav:
            buttons.append(nav)
        buttons.append([InlineKeyboardButton("Отмена", callback_data=f"discard:{nonce}")])
        if data.get("type") == "expense" and draft["quick"]:
            currency = draft["currencies"].get(data.get("wallet_id"))
            title = f"💸 {money_text(data['amount'], currency)} · {title.lower()}"
            if all(key in data or key == target for key, *_ in steps(draft)):
                title += " — выбор сразу запишет расход."
        await show_screen(update, title, InlineKeyboardMarkup(buttons))
        return state
    if draft.get("transfer"):
        source, target = (draft["currencies"][data[field]] for field in ("from_wallet", "to_wallet"))
        if source != target and "exchange_rate" not in data:
            await show_screen(update, f"Введите курс в {target} за 1 {source} или /cancel.", None)
            return RATE
    if not draft.get("transfer") and not draft["quick"] and "description" not in data:
        buttons = [[InlineKeyboardButton("Без комментария", callback_data=f"skip_note:{nonce}"),
                    InlineKeyboardButton("Отмена", callback_data=f"discard:{nonce}")]]
        await show_screen(update, "Введите комментарий или пропустите этот шаг.", InlineKeyboardMarkup(buttons))
        return DESCRIPTION
    buttons = [[InlineKeyboardButton("Подтвердить", callback_data=f"save:{nonce}"),
                InlineKeyboardButton("Отмена", callback_data=f"discard:{nonce}")]]
    await show_screen(update, "Подтвердить операцию?\n" + summary(draft), InlineKeyboardMarkup(buttons))
    return CONFIRM


def summary(draft):
    data = draft["data"]
    if draft.get("transfer"):
        source, target = (draft["currencies"][data[field]] for field in ("from_wallet", "to_wallet"))
        rate = f"\nКурс · {data['exchange_rate']} {target} за 1 {source}" if "exchange_rate" in data else ""
        return (f"Перевод · {money_text(data['amount'], source)}\n"
                f"Откуда · {draft['wallet'][data['from_wallet']]}\n"
                f"Куда · {draft['wallet'][data['to_wallet']]}{rate}")
    title = "Доход" if data["type"] == "income" else "Расход"
    currency = draft["currencies"][data["wallet_id"]]
    return (f"{title} · {money_text(data['amount'], currency)} · {draft['day']}\n"
            f"Категория · {draft['category'][data['category_id']]}\n"
            f"Счёт · {draft['wallet'][data['wallet_id']]}"
            + ("\nКомментарий · "+data["description"] if data.get("description") else ""))


async def stale(update, context):
    await acknowledge(update.callback_query)
    await show_screen(update, "Кнопка устарела. Для нового ввода /cancel и /menu.", edit=False)


async def choose(update, context):
    query = update.callback_query
    draft = context.user_data.get("draft")
    action, nonce, *args = query.data.split(":")
    if not draft:
        await stale(update, context)
        return ConversationHandler.END
    if nonce != draft["nonce"]:
        return await stale(update, context)
    await acknowledge(query)
    if time.monotonic() >= draft["expires"] or action == "discard":
        context.user_data.pop("draft")
        removed = await remove_draft(update.effective_user.id, draft["key"])
        text = "Черновик закрыт без записи." if removed is not None else "Записи нет. Повторите /cancel."
        await show_screen(update, text, main_menu())
        return ConversationHandler.END
    if action == "skip_note":
        draft["data"]["description"] = None
        draft["nonce"] = secrets.token_hex(6)
        return await persist(update, context, draft)
    if action == "save":
        return await save_draft(update, context, draft)
    target,field = next((t,f) for t,f,_,_ in steps(draft) if t not in draft["data"])
    index = int(args[0])
    if action == "page" and index < len(draft[field]):
        return await advance(update, draft, index)
    if action != field or index not in draft[field] or index == draft["data"].get("from_wallet"):
        await show_screen(update, "Используйте последний список или /cancel.", edit=False)
        return None
    draft["data"][target] = index
    draft["nonce"] = secrets.token_hex(6)
    return await persist(update, context, draft)


async def save_draft(update, context, draft):
    context.user_data.pop("draft")
    if not await remove_draft(update.effective_user.id, draft["key"]):
        await show_screen(update, "Черновик недоступен. Проверьте /history и /resume.", main_menu())
        return ConversationHandler.END
    if draft.get("transfer"):
        return await commit_transfer(update, draft)
    return await commit_entry(update, draft)


async def receive_rate(update, context):
    draft = context.user_data.get("draft")
    if not draft or time.monotonic() >= draft["expires"]:
        await update.message.reply_text("Срок ввода истёк. Начните заново через /transfer.")
        return ConversationHandler.END
    value = update.message.text.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,12})?", value) or Decimal(value) <= 0:
        await update.message.reply_text("Введите положительный курс с точностью до 12 знаков или /cancel.")
        return RATE
    draft["data"]["exchange_rate"] = value
    return await persist(update, context, draft)


async def receive_description(update, context):
    if "draft" not in context.user_data:
        await update.message.reply_text("Срок ввода истёк. Начните заново через /menu.")
        return ConversationHandler.END
    description = update.message.text.strip()
    if len(description) > 500:
        await update.message.reply_text("Сократите комментарий до 500 символов.")
        return DESCRIPTION
    draft = context.user_data["draft"]
    draft["data"]["description"] = None if description == "-" else description
    return await persist(update, context, draft)


async def commit_entry(update, draft):
    uid = update.effective_user.id
    try:
        await api_request("POST", "/entries", telegram_id=uid, update_id=draft["key"], json=draft["data"])
    except Exception:
        reply = "Не удалось подтвердить результат. Проверьте /history перед повтором."
    else:
        reply = "✅ Запись добавлена\n"+summary(draft)
        wid = draft["data"]["wallet_id"]
        try:
            rows = await api_request("GET", "/wallets", telegram_id=uid, params={"after":wid-1,"limit":1})
            if rows and rows[0]["id"] == wid:
                reply += f"\nОстаток · {money_text(rows[0]['balance'], rows[0]['currency'])}"
        except Exception:
            reply += "\nПроверьте остаток через /balance."
    try:
        await show_screen(update, reply, InlineKeyboardMarkup([
            [InlineKeyboardButton("🕘 История", callback_data="transactions"), home_button()]
        ]))
    except TelegramError as exc:
        print("Confirmation unavailable", type(exc).__name__, flush=True)
    return ConversationHandler.END


async def setup(update, context):
    return await onboarding.setup(update, context, api_request, acknowledge, parse_amount, main_menu)


def reminder_lines(plans):
    rows = []
    for rule in plans["rules"]:
        if not rule["due"]:
            continue
        title = "Расход" if rule["type"]=="expense" else "Доход"
        status = "к подтверждению" if rule["available"] else "проверьте счёт и категорию"
        rows.append(f"{rule['next_due']} · {title} · {rule['name'][:50]} · {rule['amount']} {rule.get('currency', 'RUB')} · {status}")
    for budget in plans["budgets"]:
        if budget["state"] not in ("near","over"):
            continue
        name = budget["name"] or "Все расходы"
        remaining = Decimal(budget["remaining"])
        status = "превышение" if remaining<0 else "осталось"
        rows.append(f"Лимит · {name[:50]} · {status} {abs(remaining):.2f} {budget.get('currency', 'RUB')}")
    return rows


async def reminders(update, context):
    query = update.callback_query
    if query:
        await acknowledge(query)
    offset = int(query.data.partition(":")[2]) if query else 0
    try:
        result = await api_request("GET","/plans",telegram_id=update.effective_user.id)
        rows = reminder_lines(result)
        if offset>=len(rows) or offset%6:
            offset = 0
        lines = [f"Напоминания · {len(rows)}", *rows[offset:offset+6]]
        if not rows:
            lines.append("Нет наступивших платежей или предупреждений о лимитах.")
        lines.append("Для записи платежа выберите «Записать».")
        nav = [InlineKeyboardButton(label,callback_data=f"reminders:{pos}")
               for label,pos in (("←",offset-6),("→",offset+6)) if 0<=pos<len(rows)]
        due_rules = [rule for rule in result["rules"] if rule["due"]]
        buttons = [[InlineKeyboardButton(f"Записать · {rule['name'][:24]} · {rule['amount']} {rule.get('currency', 'RUB')}",
                   callback_data=f"subpay:{rule['id']}:{rule['next_due']}:{rule['version']}")]
                   for rule in due_rules[offset:offset+6] if rule["available"] and "version" in rule]
        if nav:
            buttons.append(nav)
        buttons.append([InlineKeyboardButton("Открыть FinOps",url="https://app.sniper541.com/"),
                        InlineKeyboardButton("Планы",callback_data="plans")])
        buttons.append([home_button()])
        await show_screen(update, "\n\n".join(lines), InlineKeyboardMarkup(buttons))
    except (httpx.HTTPError,RuntimeError,KeyError,ValueError):
        await show_screen(update, "Повторите /reminders позже.", more_menu())


async def confirm_subscription(update, context):
    query = update.callback_query
    await acknowledge(query)
    _, rule_id, due, version = query.data.split(":")
    try:
        await api_request("POST", f"/plans/rules/{rule_id}/confirm", telegram_id=update.effective_user.id,
                          update_id=update.update_id, json=dict(confirm=True, due=due, version=int(version)))
        text = "Платёж записан."
    except (httpx.HTTPError, RuntimeError):
        text = "Проверьте запись и дату в /reminders."
    await update.effective_message.reply_text(text, protect_content=True)


async def deliver_subscription_reminders(bot):
    # The API commits each claim before returning it. Missing acknowledgements
    # are ambiguous and leave the claim in place across restarts.
    claims = await api_request("POST", "/plans/reminders/claim")
    claimed_at = time.monotonic()
    for claim in claims:
        try:
            await bot.send_message(
                chat_id=claim["telegram_id"], text="Подписка FinOps · проверьте дату платежа в /reminders.",
                protect_content=True,
            )
        except TelegramError:
            REMINDERS.labels("send_failed").inc()
            event("reminder_send_failed")
            continue
        try:
            await api_request("POST", f"/plans/reminders/{claim['claim_id']}/sent")
        except (httpx.HTTPError, RuntimeError):
            REMINDERS.labels("receipt_failed").inc()
            event("reminder_receipt_failed")
        else:
            REMINDERS.labels("sent").inc()
            REMINDER_DURATION.observe(time.monotonic() - claimed_at)


async def reminder_loop(bot, ready):
    await ready.wait()
    while True:
        try:
            await deliver_subscription_reminders(bot)
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError):
            REMINDERS.labels("claim_failed").inc()
            event("reminder_claim_failed")
        await asyncio.sleep(60)


async def plans(update, context):
    if update.callback_query:
        await acknowledge(update.callback_query)
    try:
        result = await api_request("GET", "/plans", telegram_id=update.effective_user.id)
        lines = [f"Планы · {result['month'][:7]}"]
        for key,title,left,right in [("budgets","Бюджеты","spent","amount"),
                                     ("goals","Цели","balance","target"),
                                     ("rules","Регулярные операции","next_due","amount")]:
            rows = result[key]
            lines.append(f"\n{title} · {len(rows)}")
            for row in rows[:5]:
                name = row["name"] or "Все расходы"
                progress = ""
                if key in ("goals","budgets") and Decimal(row[right])>0:
                    ratio = Decimal(row[left])*100/Decimal(row[right])
                    progress = f" · {ratio:.1f}%"
                lines.append(f"{name[:50]} · {row[left]} / {row[right]} {row.get('currency', 'RUB')}{progress}")
        lines.append("\nДо пяти строк в разделе. Управление и подтверждение в приложении.")
        text = "\n".join(lines)
    except (httpx.HTTPError, RuntimeError, KeyError):
        text = "Планы временно недоступны. Повторите /plans позже."
    await show_screen(update, text, InlineKeyboardMarkup([
        [InlineKeyboardButton("Подписки и лимиты", callback_data="reminders:0")], [home_button()],
    ]))



async def categories(update, context):
    return await catalog.editor(update, context, api_request, acknowledge, main_menu)


async def close_catalog(update, context):
    context.user_data.pop(catalog.STATE, None)
    await update.message.reply_text("Редактор закрыт.", reply_markup=main_menu())
    return ConversationHandler.END


PERIODS = {"day":"Сегодня", "week":"Неделя", "month":"Месяц", "year":"Год",
           "prev_day":"Вчера", "prev_week":"Прошлая неделя", "prev_month":"Прошлый месяц",
           "half":"Полугодие", "prev_half":"Прошлое полугодие", "prev_year":"Прошлый год", "quarter":"Квартал", "prev_quarter":"Прошлый квартал",
           "range":"Свои даты","all":"За всё время"}


def period_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(PERIODS[k], callback_data="period:"+k) for k in pair]
        for pair in [(k, "prev_"+k) for k in ("day","week","month","quarter","half","year")]
    ] + [[InlineKeyboardButton("За всё время", callback_data="report"),
          InlineKeyboardButton("Свои даты", callback_data="period:range")], [home_button()]])


async def period_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)
        period = "all" if query.data == "report" else query.data.partition(":")[2]
        if period not in PERIODS:
            return
        if period == "range":
            await show_screen(update, "Отправьте обе даты включительно, например /stats 01.02.2024 29.02.2024", period_buttons())
            return
        params = {"period":period.removeprefix("prev_")}
        if period.startswith("prev_"):
            params["previous"] = True
    elif not getattr(context,"args",None):
        period,params = "all",{"period":"all"}
    else:
        period = "range"
        try:
            start,end = [datetime.strptime(x,"%d.%m.%Y").date() for x in context.args]
            if not 1900 <= start.year <= end.year <= 9998 or end < start:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text("Укажите начало и конец по порядку, например /stats 01.02.2024 29.02.2024")
            return
        params = {"period":"range","on":start.isoformat(),"through":end.isoformat()}
    params["details"] = True
    try:
        result = await api_request("GET", "/reports/period",
                                   telegram_id=update.effective_user.id, params=params)
        lines = [f"📊 {PERIODS[period]} · {result['timezone']}"]
        if period != "all":
            lines.append(f"{result['start']} — {result['end']}")
        if not result["totals"]:
            lines.append("За этот период операций нет.")
        for row in result["totals"]:
            lines.extend(["", row["currency"] or "Валюта не указана",
                          f"Доходы {row['income']} · Расходы {row['expense']}",
                          f"Разница {row['net']} · Операций {row['count']}"])
            if Decimal(row["income"]) > 0:
                rate = Decimal(row["net"])*100 / Decimal(row["income"])
                lines.append(f"Доля накоплений · {rate:.1f}%")
            if row.get("daily") is not None:
                lines.append(f"В среднем за день · {row['daily']}")
            if row.get("forecast") is not None:
                lines.append(f"Прогноз месяца по текущему темпу · {row['forecast']}")
            if row.get("previous"):
                prev = row["previous"]
                lines.append(f"Прошлый период · {prev['start']} — {prev['end']}")
                lines.append(f"Расходы тогда · {prev['expense']} · изменение {Decimal(prev['change']):+.2f}")
            if Decimal(row["expense"]) and "largest_expense" in row:
                lines.append(f"Крупнейший расход · {row['largest_expense']}")
                for group in [g for g in row["groups"] if g["type"]=="expense"][:3]:
                    name = " ".join(group["name"].split())[:32]
                    lines.append(f"  {name} · {group['amount']}")
        lines.append("\n/balance — остатки · /plans — планы · /menu")
        reply = "\n".join(lines)
    except (httpx.HTTPError, KeyError, RuntimeError, ValueError):
        reply = "Не удалось получить отчёт. Повторите позже."
    await show_screen(update, reply, period_buttons())


async def transactions(update, context):
    return await journal.browse(update, context, api_request, acknowledge, parse_amount, main_menu, show_screen, home_button)


async def close_history(update, context):
    context.user_data.pop("history",None)
    await update.message.reply_text("Изменение отменено.", reply_markup=main_menu())
    return ConversationHandler.END


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)

    await show_screen(update,
        "⚙️ Профиль FinOps\n\n"
        f"Telegram ID · {update.effective_user.id}\n"
        "Войдите на app.sniper541.com и нажмите «Показать привязку». "
        "Сравните номера самостоятельно. При несовпадении не вводите финансовые данные. "
        "Отправлять ID или пароль в чат не нужно.\n\n"
        "Счета — /balance. Профиль и устройства доступны на сайте.",
        more_menu(),
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)
    after = int(query.data.split(":")[1]) if query else 0
    try:
        rows = await api_request("GET", "/wallets", telegram_id=update.effective_user.id,
                                 params={"after": after, "limit": 9})
        lines = ["Счета · остатки"]
        for row in rows[:8]:
            name = " ".join(row["name"].split())
            lines.append(f"{name} · {money_text(row['balance'], row['currency'])}")
        buttons = []
        if not rows:
            lines.append("Здесь пока нет счетов. Создайте первый через /setup.")
        else:
            lines.append("\nУчтены начальные суммы и переводы. Операции без счёта в остаток не входят.")
        pages = []
        if after:
            pages.append(InlineKeyboardButton("К началу", callback_data="balance:0"))
        if len(rows) > 8:
            pages.append(InlineKeyboardButton("Далее →", callback_data=f"balance:{rows[7]['id']}"))
        if pages:
            buttons.append(pages)
        buttons.append([InlineKeyboardButton("Открыть счета", url="https://app.sniper541.com/#wallets")])
        buttons.append([home_button()])
        await show_screen(update, "\n".join(lines), InlineKeyboardMarkup(buttons))
    except TelegramError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError):
        await show_screen(update, "Не удалось загрузить счета. Проверьте /start и повторите /balance.", main_menu())


async def help_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await acknowledge(update.callback_query)
    await show_screen(update,
        "FinOps · личные сообщения\n/income — доход\n/expense — расход\n"
        "/reminders — платежи и лимиты\n/categories — категории и архив\n/resume — продолжить черновик (10 минут)\n/transfer — перевод между счетами\n/setup — начать работу\n/plans — бюджеты и цели\n500 продукты или +200 премия\nСписок расходов: по одной строке на расход. Можно переслать из «Избранного».\n/balance — счета\n/history — последние операции\n/stats — общий отчёт\n"
        "/link — связать профиль бота с сайтом\n/recovery — сбросить пароль\n/settings — настройки\n/cancel — отмена ввода\n/menu — главное меню",
        more_menu(),
    )


async def unfinished(update, context):
    if update.callback_query:
        await acknowledge(update.callback_query)
    await show_screen(update, "Сначала завершите текущий ввод или отправьте /cancel.", edit=False)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("history",None)
    uid = update.effective_user.id
    draft = context.user_data.pop("draft", None)
    try:
        key = draft["key"] if draft else (await api_request("GET","/draft",telegram_id=uid) or {}).get("draft_key")
        ok = key is None or await remove_draft(uid, key) is not None
    except (httpx.HTTPError, RuntimeError):
        ok = False
    await update.message.reply_text(
        "Операция отменена." if ok else "Ввод остановлен. Повторите /cancel для очистки черновика.",
        reply_markup=main_menu(),
    )

    return ConversationHandler.END


async def safe_error(update, context):
    FAILURES.labels("handler").inc()
    event("handler_failed")


def build(worker):
    application = (
        Application.builder()
        .updater(None)
        .token(str(BOT_ID) + ":worker")
        .base_url(lambda _: ORIGIN)
        .base_file_url(lambda _: ORIGIN + "/unsupported/files")
        .request(worker)
        .get_updates_request(worker)
        .build()
    )
    application.add_error_handler(safe_error)

    application.add_handler(TypeHandler(Update, private_chat_only), group=-2)
    application.add_handler(TypeHandler(Update, FloodGuard()), group=-1)

    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*[+-]?[0-9][^\r\n]*[\r\n]+\s*\S"),
        expense_list,
    ))

    transaction_handler = ConversationHandler(
        entry_points=[
            CommandHandler("setup", setup),
            CallbackQueryHandler(setup, pattern="^setup$"),
            CommandHandler("history", transactions),
            CallbackQueryHandler(transactions, pattern="^(transactions$|hist:)"),
            CommandHandler("categories", categories),
            CallbackQueryHandler(categories, pattern="^categories$"),
            CommandHandler("resume", resume),
            CallbackQueryHandler(resume, pattern="^nav:resume$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^[+-]?[0-9]"), quick_entry),
            CommandHandler("transfer", begin_transfer),
            CallbackQueryHandler(begin_transfer, pattern="^transfer$"),
            CommandHandler(["income", "expense"], begin_transaction),
            CallbackQueryHandler(
                begin_transaction,
                pattern="^(add_income|add_expense)$",
            ),
        ],
        states={
            onboarding.STATE: [
                CommandHandler(["setup","cancel"], setup),
                CommandHandler("resume", unfinished),
                CallbackQueryHandler(unfinished, pattern="^nav:resume$"),
                CallbackQueryHandler(setup, pattern="^(setup$|init:)"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, setup),
            ],
            journal.EDIT: [
                CommandHandler("cancel", close_history),
                CommandHandler("resume", unfinished),
                CallbackQueryHandler(unfinished, pattern="^nav:resume$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, transactions),
            ],
            catalog.STATE: [
                CommandHandler("cancel", close_catalog),
                CommandHandler("categories", categories),
                CommandHandler("resume", unfinished),
                CallbackQueryHandler(unfinished, pattern="^nav:resume$"),
                CallbackQueryHandler(categories, pattern="^(categories$|cat:)"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, categories),
            ],
            AMOUNT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_amount,
                )
            ],
            CATEGORY: [CallbackQueryHandler(choose, pattern=r"^(category|page):[a-f0-9]{12}:[0-9]{1,19}$"),
                       CallbackQueryHandler(choose, pattern=r"^discard:[a-f0-9]{12}$")],
            WALLET: [CallbackQueryHandler(choose, pattern=r"^(wallet|page):[a-f0-9]{12}:[0-9]{1,19}$"),
                       CallbackQueryHandler(choose, pattern=r"^discard:[a-f0-9]{12}$")],
            CONFIRM: [CallbackQueryHandler(choose, pattern=r"^(save|discard):[a-f0-9]{12}$")],
            RATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_rate)],
            DESCRIPTION: [
                CallbackQueryHandler(choose, pattern=r"^(skip_note|discard):[a-f0-9]{12}$"),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_description,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("resume", resume),
            CallbackQueryHandler(resume, pattern="^nav:resume$"),
            CommandHandler(["income","expense","transfer","categories","history","setup"], unfinished),
            CallbackQueryHandler(unfinished, pattern="^(add_income|add_expense|transfer|categories|transactions|setup|hist:.*)$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, unfinished),
        ],
    )

    application.add_handler(CommandHandler(["link", "linkaccept", "linkconfirm", "linkcancel"], link_account))
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("recovery", recover_password))
    application.add_handler(CommandHandler("menu", menu))
    application.add_handler(CallbackQueryHandler(menu, pattern="^nav:home$"))
    application.add_handler(CallbackQueryHandler(more, pattern="^nav:more$"))

    application.add_handler(transaction_handler)
    application.add_handler(CallbackQueryHandler(stale, pattern="^(init:|setup_(cash|defaults)$)"))
    application.add_handler(CommandHandler("reminders", reminders))
    application.add_handler(CallbackQueryHandler(reminders, pattern=r"^reminders:[0-9]{1,8}$"))
    application.add_handler(CallbackQueryHandler(confirm_subscription, pattern=r"^subpay:[0-9]{1,19}:[0-9]{4}-[0-9]{2}-[0-9]{2}:[0-9]{1,19}$"))
    application.add_handler(CommandHandler("plans", plans))
    application.add_handler(CallbackQueryHandler(plans, pattern="^plans$"))
    application.add_handler(CallbackQueryHandler(stale, pattern="^(save|discard|wallet|category|page|skip_note):"))
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CallbackQueryHandler(balance, pattern=r"^balance:[0-9]{1,19}$"))
    application.add_handler(CommandHandler("help", help_menu))
    application.add_handler(CallbackQueryHandler(help_menu, pattern="^help$"))

    application.add_handler(CommandHandler("stats", period_report))
    application.add_handler(CallbackQueryHandler(period_report, pattern=r"^period:((prev_)?(day|week|month|quarter|half|year)|range)$"))
    application.add_handler(CommandHandler("settings", settings))
    application.add_handler(CommandHandler("cancel", cancel))

    application.add_handler(CallbackQueryHandler(stale, pattern="^cat:"))
    application.add_handler(
        CallbackQueryHandler(period_report, pattern="^report$")
    )

    application.add_handler(
        CallbackQueryHandler(settings, pattern="^settings$")
    )

    return application


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        with serve_metrics(os.getenv("METRICS_PORT")):
            asyncio.run(serve(build, reminder_loop))
    except Exception:
        event("startup_failed")
        raise SystemExit(1) from None
