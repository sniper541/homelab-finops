const alertNames = new Set([
  "FinOpsDeliveryProbe",
  "FinOpsBotUnavailable",
  "FinOpsAPIUnavailable",
  "FinOpsBackupFailed",
  "FinOpsBackupCheckStale",
  "FinOpsPostgreSQLDown",
]);

async function authorized(request, secret) {
  const header = request.headers.get("Authorization");
  if (!header || !secret) return false;
  const encoder = new TextEncoder();
  const actual = encoder.encode(header);
  const expected = encoder.encode(`Bearer ${secret}`);
  return actual.length === expected.length && crypto.subtle.timingSafeEqual(actual, expected);
}

async function telegram(token, method, body) {
  const response = await fetch(`https://api.telegram.org/bot${token}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    redirect: "manual",
    signal: AbortSignal.timeout(8000),
  });
  const result = response.ok && await response.json();
  if (result?.ok !== true) throw new Error("Telegram request failed");
  return result.result;
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    const setup = pathname === "/setup-chat" && !env.TELEGRAM_CHAT_ID;
    if (request.method !== "POST" || (!setup && pathname !== "/alerts")) {
      return new Response(null, { status: 404 });
    }
    if (!await authorized(request, env.ALERTS_RELAY_SECRET)) {
      return new Response(null, { status: 401 });
    }
    if (!env.TELEGRAM_BOT_TOKEN || (!setup && !/^[1-9]\d*$/.test(env.TELEGRAM_CHAT_ID))) {
      return new Response(null, { status: 503 });
    }

    try {
      if (setup) {
        const updates = await telegram(env.TELEGRAM_BOT_TOKEN, "getUpdates", { timeout: 0 });
        const chats = new Set(updates.flatMap(({ message }) =>
          message?.chat?.type === "private" && message.text === "/start" &&
          Number.isSafeInteger(message.chat.id) && message.chat.id > 0
            ? [String(message.chat.id)]
            : []
        ));
        if (chats.size !== 1) return new Response(null, { status: 409 });
        return Response.json({ chatId: [...chats][0] }, { headers: { "Cache-Control": "no-store" } });
      }
      const payload = await request.json().catch(() => null);
      if (!alertNames.has(payload?.alertname) || !["firing", "resolved"].includes(payload.status)) {
        return new Response(null, { status: 400 });
      }
      await telegram(env.TELEGRAM_BOT_TOKEN, "sendMessage", {
        chat_id: env.TELEGRAM_CHAT_ID,
        text: `FinOps ${payload.status}: ${payload.alertname}`,
      });
      return new Response(null, { status: 204 });
    } catch {
      return new Response(null, { status: 502 });
    }
  },
};
