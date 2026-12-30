"""Per-user admission for one sequential private-chat poller."""
from collections import OrderedDict
from time import monotonic

from observability import RATE_LIMITED
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop


class FloodGuard:
    def __init__(self):
        self.buckets = OrderedDict()

    def check(self, uid, cancel, now):
        # Store only an authenticated ID, timestamps and a budget. Evict idle entries.
        while self.buckets and next(iter(self.buckets.values()))[0] <= now-300:
            self.buckets.popitem(last=False)
        last, credit, reserved, warned = self.buckets.pop(uid,(now,12.0,1.0,float("-inf")))
        credit = min(12.0,credit+max(0,now-last))
        reserved = min(1.0,reserved+max(0,now-last)/3)
        allowed = True
        if cancel and reserved >= 1:
            reserved -= 1
        elif credit >= 1:
            credit -= 1
        else:
            allowed = False
        notify = not allowed and now-warned >= 15
        self.buckets[uid] = (now,credit,reserved,now if notify else warned)
        if len(self.buckets)>4096:
            self.buckets.popitem(last=False)
        return allowed, notify

    async def __call__(self, update, context):
        text = update.message.text if update.message else None
        cancel = (text or "").partition("@")[0].strip().lower()=="/cancel"
        allowed,notify = self.check(update.effective_user.id,cancel,monotonic())
        if allowed:
            return
        RATE_LIMITED.inc()
        if notify:
            warning = "Слишком часто. Действие пропущено. Подождите несколько секунд и повторите."
            try:
                if update.callback_query:
                    await update.callback_query.answer(warning)
                else:
                    await update.effective_message.reply_text(warning,protect_content=True)
            except TelegramError:
                pass
        raise ApplicationHandlerStop
