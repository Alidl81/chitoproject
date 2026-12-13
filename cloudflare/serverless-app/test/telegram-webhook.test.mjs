import test from "node:test";
import assert from "node:assert/strict";
import { constantTimeSecretMatch, MAX_UPDATE_BYTES, receiveTelegramUpdate } from "../src/telegram-webhook.mjs";
import worker from "../src/index.mjs";

const SECRET = "dev_only_secret_0123456789";

function makeBindings({ inserted = true, status = "pending", failQueue = false } = {}) {
  const calls = { insert: 0, select: 0, queued: [] };
  const db = {
    prepare(sql) {
      return {
        bind(...args) {
          return {
            async first() {
              if (sql.startsWith("INSERT")) {
                calls.insert += 1;
                return inserted ? { id: 41, status } : null;
              }
              calls.select += 1;
              return { id: 41, status };
            },
          };
        },
      };
    },
  };
  const queue = {
    async send(message) {
      if (failQueue) throw new Error("simulated queue outage");
      calls.queued.push(message);
    },
  };
  return { APP_MODE: "enabled", DB: db, INCOMING_QUEUE: queue, TELEGRAM_WEBHOOK_SECRET: SECRET, calls };
}

function makeRequest({ method = "POST", path = "/api/telegram/webhook", type = "application/json", secret = SECRET, body = "{\"update_id\":1,\"message\":{\"text\":\"safe test\"}}" } = {}) {
  const headers = {};
  if (type !== null) headers["content-type"] = type;
  if (secret !== null) headers["x-telegram-bot-api-secret-token"] = secret;
  return new Request(`https://example.test${path}`, { method, headers, body: method === "GET" ? undefined : body });
}

test("compares Telegram secrets without accepting missing, malformed, or altered values", () => {
  return Promise.all([
    constantTimeSecretMatch(SECRET, SECRET).then(value => assert.equal(value, true)),
    constantTimeSecretMatch(`${SECRET}x`, SECRET).then(value => assert.equal(value, false)),
    constantTimeSecretMatch("", SECRET).then(value => assert.equal(value, false)),
    constantTimeSecretMatch(`${SECRET}\n`, SECRET).then(value => assert.equal(value, false)),
  ]);
});

test("queues a valid update after durable inbox insertion", async () => {
  const env = makeBindings();
  const response = await receiveTelegramUpdate(makeRequest(), env);
  assert.equal(response.status, 200);
  assert.deepEqual(env.calls.queued, [{ type: "telegram_update", inbox_id: 41 }]);
});

test("re-enqueues a duplicate update only while its inbox row is pending", async () => {
  const pending = makeBindings({ inserted: false, status: "pending" });
  assert.equal((await receiveTelegramUpdate(makeRequest(), pending)).status, 200);
  assert.equal(pending.calls.select, 1);
  assert.equal(pending.calls.queued.length, 1);

  const processed = makeBindings({ inserted: false, status: "processed" });
  assert.equal((await receiveTelegramUpdate(makeRequest(), processed)).status, 200);
  assert.equal(processed.calls.queued.length, 0);
});

test("fails closed before persistence when the app or webhook secret is absent", async () => {
  const disabled = makeBindings();
  disabled.APP_MODE = "disabled";
  assert.equal((await receiveTelegramUpdate(makeRequest(), disabled)).status, 503);
  assert.equal(disabled.calls.insert, 0);

  const missingSecret = makeBindings();
  missingSecret.TELEGRAM_WEBHOOK_SECRET = "";
  assert.equal((await receiveTelegramUpdate(makeRequest(), missingSecret)).status, 503);
  assert.equal(missingSecret.calls.insert, 0);
});

test("rejects unauthorized, wrong-method, wrong-content-type, invalid JSON, and invalid updates", async () => {
  const env = makeBindings();
  assert.equal((await receiveTelegramUpdate(makeRequest({ secret: null }), env)).status, 401);
  assert.equal((await receiveTelegramUpdate(makeRequest({ secret: "wrong" }), env)).status, 401);
  assert.equal((await receiveTelegramUpdate(makeRequest({ method: "GET" }), env)).status, 405);
  assert.equal((await receiveTelegramUpdate(makeRequest({ type: "text/plain" }), env)).status, 415);
  assert.equal((await receiveTelegramUpdate(makeRequest({ body: "{" }), env)).status, 400);
  assert.equal((await receiveTelegramUpdate(makeRequest({ body: "{\"update_id\":-1}" }), env)).status, 400);
  assert.equal(env.calls.insert, 0);
});

test("enforces the 1 MiB request-body cap before D1 persistence", async () => {
  const env = makeBindings();
  const response = await receiveTelegramUpdate(makeRequest({ body: "x".repeat(MAX_UPDATE_BYTES + 1) }), env);
  assert.equal(response.status, 413);
  assert.equal(env.calls.insert, 0);
});

test("does not acknowledge a failed database or queue handoff", async () => {
  const env = makeBindings({ failQueue: true });
  assert.equal((await receiveTelegramUpdate(makeRequest(), env)).status, 503);
  assert.equal(env.calls.insert, 1);
});

test("queue consumer acknowledges only missing or already processed inbox records", async () => {
  const calls = [];
  const messages = [
    { body: { inbox_id: 1 }, ack: () => calls.push("ack-1"), retry: () => calls.push("retry-1") },
    { body: { inbox_id: 2 }, ack: () => calls.push("ack-2"), retry: options => calls.push(`retry-2-${options.delaySeconds}`) },
    { body: { inbox_id: "invalid" }, ack: () => calls.push("ack-invalid"), retry: () => calls.push("retry-invalid") },
  ];
  const env = {
    DB: {
      prepare() {
        return { bind(id) { return { first: async () => id === 1 ? { status: "processed" } : { status: "pending" } }; } };
      },
    },
  };
  await worker.queue({ messages }, env);
  assert.deepEqual(calls, ["ack-1", "retry-2-60", "ack-invalid"]);
});

test("queue consumer retries D1 failures without acknowledging the durable update", async () => {
  const calls = [];
  const env = { DB: { prepare() { throw new Error("simulated D1 outage"); } } };
  await worker.queue({ messages: [{ body: { inbox_id: 5 }, ack: () => calls.push("ack"), retry: () => calls.push("retry") }] }, env);
  assert.deepEqual(calls, ["retry"]);
});

test("worker exposes a non-secret health response and rejects altered webhook paths", async () => {
  const health = await worker.fetch(new Request("https://example.test/health"), { APP_MODE: "disabled" });
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { service: "chito-project-serverless", state: "scaffold_only" });

  const alteredPath = await worker.fetch(new Request("https://example.test/api/telegram/webhook?x=1", { method: "POST" }), {});
  assert.equal(alteredPath.status, 404);
});
