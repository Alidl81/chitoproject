import { receiveTelegramUpdate } from "./telegram-webhook.mjs";

function response(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health" && request.method === "GET") {
      return response(200, { service: "chito-project-serverless", state: env.APP_MODE === "enabled" ? "enabled" : "scaffold_only" });
    }
    if (url.pathname === "/api/telegram/webhook" && url.search === "") return receiveTelegramUpdate(request, env);
    return response(404, { ok: false, error: "not_found" });
  },

  async queue(batch, env) {
    for (const message of batch.messages) {
      const inboxId = message.body?.inbox_id;
      if (!Number.isSafeInteger(inboxId) || inboxId < 1) {
        message.ack();
        continue;
      }
      try {
        const row = await env.DB.prepare("SELECT status FROM incoming_updates WHERE id = ?")
          .bind(inboxId).first();
        if (!row || row.status === "processed") {
          message.ack();
          continue;
        }
      } catch {
        // Keep the durable inbox row and retry when D1 is available again.
      }

      // The Python business handlers have not yet been ported. Leave the queue
      // message unacknowledged so it reaches the configured DLQ instead of
      // discarding a customer update or sending a misleading response.
      message.retry({ delaySeconds: 60 });
    }
  },
};
