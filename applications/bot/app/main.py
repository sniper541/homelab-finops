import os
import re
from decimal import Decimal

import httpx
from service_auth import access_token
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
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
import asyncio
import logging
from uuid import NAMESPACE_URL, uuid5
from gateway import BOT_ID, ORIGIN, serve

API_URL = os.getenv("FINOPS_API_URL", "https://api.sniper541.com")

AMOUNT, CATEGORY, DESCRIPTION = range(3)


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


def main_menu():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💰 Доход", callback_data="add_income"),
                InlineKeyboardButton("💸 Расход", callback_data="add_expense"),
            ],
            [
                InlineKeyboardButton("💳 Счета", callback_data="balance:0"),
                InlineKeyboardButton("🌐 Открыть приложение", url="https://app.sniper541.com/"),
            ],
            [
                InlineKeyboardButton("📂 Категории", callback_data="categories"),
                InlineKeyboardButton("📊 Отчёт", callback_data="report"),
            ],
            [
                InlineKeyboardButton("🧾 Операции", callback_data="transactions"),
                InlineKeyboardButton("⚙️ Настройки", callback_data="settings"),
            ],
        ]
    )


async def api_request(method: str, path: str, *, telegram_id: int, update_id=None, **kwargs):
    token = await access_token()
    headers = {"Authorization": f"Bearer {token}", "X-Telegram-User-ID": str(telegram_id)}
    if update_id is not None:
        headers["Idempotency-Key"] = str(uuid5(NAMESPACE_URL, f"telegram:{BOT_ID}:{update_id}"))
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        response = await client.request(
            method,
            f"{API_URL}/bot{path}",
            headers=headers,
            **kwargs,
        )
        response.raise_for_status()
        return response.json()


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


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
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

        await update.message.reply_text(
            f"Привет, {update.effective_user.first_name}! 👋\n\n"
            "FinOps поможет учитывать доходы и расходы.",
            reply_markup=main_menu(),
        )
    except TelegramError:
        raise
    except Exception:
        await update.message.reply_text(
            "Не удалось подключиться к FinOps API. Попробуй позже."
        )


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(update.effective_user)
    context.user_data["user_id"] = user["id"]

    await update.message.reply_text(
        "Главное меню:",
        reply_markup=main_menu(),
    )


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
    await ensure_user(update, context)
    context.user_data["transaction_type"] = "income" if income else "expense"
    await update.effective_message.reply_text("Введите сумму дохода:" if income else "Введите сумму расхода:")

    return AMOUNT


async def receive_amount(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    try:
        amount = parse_amount(update.message.text)
    except ValueError:
        await update.message.reply_text(
            "Введите положительное число, например: 1500"
        )
        return AMOUNT

    context.user_data["amount"] = amount

    telegram_id = await ensure_user(update, context)
    transaction_type = context.user_data["transaction_type"]

    categories = await api_request(
        "GET",
        "/categories",
        telegram_id=telegram_id,
        params={
            "type": transaction_type,
        },
    )

    if not categories:
        await update.message.reply_text(
            "Для этого типа операций пока нет категорий.\n"
            "В приложении выберите рублёвый счёт и создайте категорию при вводе операции.",
            reply_markup=main_menu(),
        )
        return ConversationHandler.END

    keyboard = []

    for category in categories:
        title = f"{category.get('icon') or '📁'} {category['name']}"

        keyboard.append(
            [
                InlineKeyboardButton(
                    title,
                    callback_data=f"category:{category['id']}",
                )
            ]
        )

    await update.message.reply_text(
        "Выберите категорию:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )

    return CATEGORY


async def receive_category(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await acknowledge(query)

    category_id = int(query.data.split(":")[1])
    context.user_data["category_id"] = category_id

    await query.message.reply_text(
        "Введите комментарий к операции.\n"
        "Если комментарий не нужен — отправьте -"
    )

    return DESCRIPTION


async def receive_description(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    description = update.message.text.strip()

    if description == "-":
        description = None

    telegram_id = await ensure_user(update, context)

    try:
        transaction = await api_request(
            "POST",
            "/transactions",
            telegram_id=telegram_id,
            update_id=update.update_id,
            json={
                "category_id": context.user_data["category_id"],
                "amount": context.user_data["amount"],
                "description": description,
            },
        )

    except Exception:
        reply = "Не удалось подтвердить результат. Проверьте /history перед повтором."
    else:
        income = context.user_data["transaction_type"] == "income"
        title = "💰 Доход добавлен" if income else "💸 Расход добавлен"
        reply = f"{title}\nСумма: {transaction['amount']}"
    try:
        await update.message.reply_text(reply, reply_markup=main_menu())
    except Exception as exc:
        # A lost Telegram acknowledgement must not re-open the posting step.
        print("Confirmation unavailable", type(exc).__name__, flush=True)

    return ConversationHandler.END


async def categories(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await acknowledge(query)

    telegram_id = await ensure_user(update, context)

    try:
        result = await api_request(
            "GET",
            "/categories",
            telegram_id=telegram_id,
        )

        if not result:
            text = "Категорий пока нет."
        else:
            income = []
            expense = []

            for category in result:
                line = (
                    f"{category.get('icon') or '📁'} "
                    f"{category['name']}"
                )

                if category["type"] == "income":
                    income.append(line)
                else:
                    expense.append(line)

            text = "📂 Категории\n\n"

            text += "💰 Доходы:\n"
            text += "\n".join(income) if income else "—"
            text += "\n\n💸 Расходы:\n"
            text += "\n".join(expense) if expense else "—"

        await query.message.reply_text(
            text,
            reply_markup=main_menu(),
        )

    except TelegramError:
        raise
    except Exception:
        await query.message.reply_text(
            "Не удалось получить категории.",
            reply_markup=main_menu(),
        )


PERIODS = {"day":"День", "week":"Неделя", "month":"Месяц", "year":"Год"}


def period_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(PERIODS[k], callback_data="period:"+k) for k in pair]
        for pair in (("day", "week"), ("month", "year"))
    ] + [[InlineKeyboardButton("За всё время", callback_data="report")]])


async def period_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await acknowledge(query)
    period = query.data.partition(":")[2]
    if period not in PERIODS:
        return
    try:
        result = await api_request("GET", "/reports/period",
                                   telegram_id=update.effective_user.id, params={"period":period})
        lines = [f"📊 {PERIODS[period]} · {result['timezone']}",
                 f"{result['start']} — {result['end']}"]
        if not result["totals"]:
            lines.append("За этот период операций нет.")
        for row in result["totals"]:
            lines.extend(["", row["currency"] or "Валюта не указана",
                          f"Операций: {row['count']}", f"Доходы: {row['income']}",
                          f"Расходы: {row['expense']}", f"Разница: {row['net']}"])
        lines.append("\n/menu — главное меню")
        reply = "\n".join(lines)
    except (httpx.HTTPError, KeyError, RuntimeError, ValueError):
        reply = "Не удалось получить отчёт. Повторите позже."
    await update.effective_message.reply_text(reply, reply_markup=period_buttons(), protect_content=True)


async def report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)

    telegram_id = update.effective_user.id

    try:
        result = await api_request(
            "GET",
            "/reports/summary",
            telegram_id=telegram_id,
        )

        await update.effective_message.reply_text(
            "📊 Общий отчёт\n\n"
            f"💰 Доходы: {result['income']}\n"
            f"💸 Расходы: {result['expense']}\n"
            f"💳 Баланс: {result['balance']}\n\nВыберите период или /menu",
            reply_markup=period_buttons(), protect_content=True,
        )

    except TelegramError:
        raise
    except Exception:
        await update.effective_message.reply_text(
            "Не удалось получить отчёт.",
            reply_markup=main_menu(),
        )


async def transactions(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    if query:
        await acknowledge(query)

    telegram_id = update.effective_user.id

    try:
        result = await api_request(
            "GET",
            "/transactions",
            telegram_id=telegram_id,
            params={
                    "limit": 10,
            },
        )

        if not result:
            text = "🧾 Операций пока нет."
        else:
            lines = ["🧾 Последние операции\n"]

            for item in result:
                category = item.get("category") or {}
                category_type = category.get("type")

                icon = "💰" if category_type == "income" else "💸"

                category_name = category.get("name", "Без категории")

                lines.append(
                    f"{icon} {item['amount']} — {category_name}"
                )

            text = "\n".join(lines)

        await update.effective_message.reply_text(
            text,
            reply_markup=main_menu(),
        )

    except TelegramError:
        raise
    except Exception:
        await update.effective_message.reply_text(
            "Не удалось получить операции.",
            reply_markup=main_menu(),
        )


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)

    await update.effective_message.reply_text(
        "⚙️ Профиль FinOps\n\n"
        f"Telegram ID · {update.effective_user.id}\n"
        "Войдите на app.sniper541.com и нажмите «Показать привязку». "
        "Сравните номера самостоятельно. При несовпадении не вводите финансовые данные. "
        "Отправлять ID или пароль в чат не нужно.\n\n"
        "Счета — /balance. Профиль и устройства доступны на сайте.",
        protect_content=True,
        disable_web_page_preview=True,
        reply_markup=main_menu(),
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await acknowledge(query)
    after = int(query.data.split(":")[1]) if query else 0
    message = update.effective_message
    try:
        rows = await api_request("GET", "/wallets", telegram_id=update.effective_user.id,
                                 params={"after": after, "limit": 9})
        lines = ["Счета · остатки"]
        for row in rows[:8]:
            name = " ".join(row["name"].split())
            amount = format(Decimal(row["balance"]), ",.2f").replace(",", " ").replace(".", ",")
            lines.append(f"{name} · {amount} {row['currency']}")
        buttons = []
        if not rows:
            lines.append("Здесь пока нет счетов. Добавьте счёт в приложении.")
        else:
            lines.append("\nУчтены начальные суммы и переводы. Операции без счёта в остаток не входят.")
        if len(rows) > 8:
            buttons.append([InlineKeyboardButton("Далее →", callback_data=f"balance:{rows[7]['id']}")])
        buttons.append([InlineKeyboardButton("Открыть счета", url="https://app.sniper541.com/#wallets")])
        await message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons),
                                 disable_web_page_preview=True)
    except TelegramError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError):
        await message.reply_text("Не удалось загрузить счета. Проверьте регистрацию через /start и повторите /balance.")


async def help_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "FinOps · личные сообщения\n/income — доход\n/expense — расход\n"
        "/balance — счета\n/history — последние операции\n/stats — общий отчёт\n"
        "/link — связать профиль бота с сайтом\n/settings — настройки\n/cancel — отмена ввода\n/menu — главное меню",
        reply_markup=main_menu(),
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Операция отменена.",
        reply_markup=main_menu(),
    )

    return ConversationHandler.END


async def safe_error(update, context):
    print("Handler failure", type(context.error).__name__, flush=True)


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

    application.add_handler(TypeHandler(Update, private_chat_only), group=-1)

    transaction_handler = ConversationHandler(
        entry_points=[
            CommandHandler(["income", "expense"], begin_transaction),
            CallbackQueryHandler(
                begin_transaction,
                pattern="^(add_income|add_expense)$",
            ),
        ],
        states={
            AMOUNT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_amount,
                )
            ],
            CATEGORY: [
                CallbackQueryHandler(
                    receive_category,
                    pattern=r"^category:\d+$",
                )
            ],
            DESCRIPTION: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_description,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
        ],
    )

    application.add_handler(CommandHandler(["link", "linkaccept", "linkconfirm", "linkcancel"], link_account))
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("menu", menu))

    application.add_handler(transaction_handler)
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CallbackQueryHandler(balance, pattern=r"^balance:[0-9]{1,19}$"))
    application.add_handler(CommandHandler("help", help_menu))
    application.add_handler(CommandHandler("history", transactions))
    application.add_handler(CommandHandler("stats", report))
    application.add_handler(CallbackQueryHandler(period_report, pattern=r"^period:(day|week|month|year)$"))
    application.add_handler(CommandHandler("settings", settings))
    application.add_handler(CommandHandler("cancel", cancel))

    application.add_handler(
        CallbackQueryHandler(categories, pattern="^categories$")
    )
    application.add_handler(
        CallbackQueryHandler(report, pattern="^report$")
    )
    application.add_handler(
        CallbackQueryHandler(transactions, pattern="^transactions$")
    )
    application.add_handler(
        CallbackQueryHandler(settings, pattern="^settings$")
    )

    return application


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(serve(build))
    except Exception as exc:
        print("Startup failed", type(exc).__name__, flush=True)
        raise SystemExit(1) from None
