const readMethods = new Set(["getMe", "getWebhookInfo"]);
const methods = new Set(["getMe", "getWebhookInfo", "getUpdates", "sendMessage", "sendPhoto"]);

function failure(status) {
  return new Response(null, { status, headers: { "Cache-Control": "no-store" } });
}

function authorized(header, secret) {
  if (!header?.startsWith("Bearer ") || header.length !== 71) return false;
  const received = header.slice(7);
  let difference = 0;
  for (let i = 0; i < secret.length; i++) {
    difference |= received.charCodeAt(i) ^ secret.charCodeAt(i);
  }
  return difference === 0;
}

export default {
  async fetch(request, env) {
    const method = new URL(request.url).pathname.slice(1);
    if (request.method !== "POST" || !methods.has(method)) return failure(404);

    const secret = env.TELEGRAM_RELAY_SECRET;
    const token = env.TELEGRAM_BOT_TOKEN;
    if (!/^[a-f0-9]{64}$/.test(secret) || !/^\d+:[A-Za-z0-9_-]+$/.test(token)) {
      return failure(503);
    }
    if (!authorized(request.headers.get("Authorization"), secret)) return failure(401);

    if (!request.headers.get("Content-Type")?.startsWith("application/json")) return failure(415);
    const readOnly = readMethods.has(method);
    try {
      const options = { method: readOnly ? "GET" : "POST", redirect: "manual" };
      if (!readOnly) {
        options.headers = { "Content-Type": "application/json" };
        options.body = await request.arrayBuffer();
      }
      const response = await fetch(`https://api.telegram.org/bot${token}/${method}`, options);
      if (response.status >= 300 && response.status < 400) {
        console.warn("Telegram upstream redirect", method, response.status);
        return failure(502);
      }
      return new Response(response.body, {
        status: response.status,
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
      });
    } catch (error) {
      console.warn("Telegram upstream request failed", method, error?.name);
      return failure(502);
    }
  },
};
