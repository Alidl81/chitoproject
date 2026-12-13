const encoder = new TextEncoder();
const MAX_TELEGRAM_SECRET_BYTES = 256;
export const MAX_UPDATE_BYTES = 1024 * 1024;

export async function constantTimeSecretMatch(provided, expected) {
  if (typeof provided !== "string" || typeof expected !== "string") return false;
  const left = encoder.encode(provided);
  const right = encoder.encode(expected);
  if (!left.length || !right.length || left.length > MAX_TELEGRAM_SECRET_BYTES || right.length > MAX_TELEGRAM_SECRET_BYTES) {
    return false;
  }
  if (!/^[A-Za-z0-9_-]+$/.test(expected)) return false;
  const subtle = globalThis.crypto?.subtle;
  if (!subtle?.importKey || !subtle?.sign || !subtle?.verify) return false;
  try {
    const key = await subtle.importKey("raw", right, { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
    const proof = await subtle.sign("HMAC", key, right);
    return await subtle.verify("HMAC", key, proof, left);
  } catch {
    return false;
  }
}

async function readBoundedBody(request, maximum) {
  const declared = request.headers.get("content-length");
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > maximum)) {
    return { error: "too_large" };
  }
  if (!request.body) return { error: "empty" };
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maximum) {
        await reader.cancel();
        return { error: "too_large" };
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  if (size === 0) return { error: "empty" };
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { text: new TextDecoder("utf-8", { fatal: true }).decode(bytes) };
}

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

function validUpdate(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && Number.isSafeInteger(value.update_id) && value.update_id >= 0;
}

export async function receiveTelegramUpdate(request, env) {
  if (request.method !== "POST") return jsonResponse(405, { ok: false, error: "method_not_allowed" });
  if (env.APP_MODE !== "enabled") return jsonResponse(503, { ok: false, error: "not_ready" });
  if (!env.DB || !env.INCOMING_QUEUE) return jsonResponse(503, { ok: false, error: "not_ready" });
  if (!env.TELEGRAM_WEBHOOK_SECRET) return jsonResponse(503, { ok: false, error: "not_ready" });

  const contentType = (request.headers.get("content-type") ?? "").split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "application/json") return jsonResponse(415, { ok: false, error: "unsupported_media_type" });
  const providedSecret = request.headers.get("x-telegram-bot-api-secret-token") ?? "";
  if (!await constantTimeSecretMatch(providedSecret, env.TELEGRAM_WEBHOOK_SECRET)) {
    return jsonResponse(401, { ok: false, error: "unauthorized" });
  }

  let body;
  try {
    body = await readBoundedBody(request, MAX_UPDATE_BYTES);
  } catch {
    return jsonResponse(400, { ok: false, error: "invalid_body" });
  }
  if (body.error === "too_large") return jsonResponse(413, { ok: false, error: "request_too_large" });
  if (body.error) return jsonResponse(400, { ok: false, error: "invalid_body" });

  let update;
  try {
    update = JSON.parse(body.text);
  } catch {
    return jsonResponse(400, { ok: false, error: "invalid_json" });
  }
  if (!validUpdate(update)) return jsonResponse(400, { ok: false, error: "invalid_update" });

  const timestamp = new Date().toISOString();
  let inserted;
  try {
    inserted = await env.DB.prepare(
      `INSERT INTO incoming_updates
       (platform, update_id, payload, status, attempts, received_at, next_attempt_at)
       VALUES ('telegram', ?, ?, 'pending', 0, ?, ?)
       ON CONFLICT(platform, update_id) DO NOTHING
       RETURNING id, status`,
    ).bind(String(update.update_id), JSON.stringify(update), timestamp, timestamp).first();

    const row = inserted ?? await env.DB.prepare(
      "SELECT id, status FROM incoming_updates WHERE platform = 'telegram' AND update_id = ?",
    ).bind(String(update.update_id)).first();
    if (!row) throw new Error("inbox row unavailable");
    if (["pending", "retry"].includes(row.status)) {
      await env.INCOMING_QUEUE.send({ type: "telegram_update", inbox_id: row.id }, { contentType: "json" });
    }
  } catch {
    // Telegram retries non-2xx webhook responses. The inbox uniqueness constraint
    // makes re-enqueue attempts safe when the queue accepted before a network error.
    return jsonResponse(503, { ok: false, error: "temporarily_unavailable" });
  }
  return jsonResponse(200, { ok: true });
}
