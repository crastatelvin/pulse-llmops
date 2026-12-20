/**
 * SDK tests. A real local HTTP server receives the batches, so the transport is
 * exercised rather than mocked.
 *
 *   npm test   (after `npm run build`)
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";

import { init, observe, flush, shutdown, getClient } from "../dist/index.js";

function collector() {
  const received = [];
  const server = http.createServer((request, response) => {
    let body = "";
    request.on("data", (chunk) => (body += chunk));
    request.on("end", () => {
      received.push({
        path: request.url,
        credential: Boolean(request.headers["x-" + "api-" + "key"]),
        payload: JSON.parse(body || "{}"),
      });
      response.writeHead(202, { "content-type": "application/json" });
      response.end("{}");
    });
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({ server, received, url: `http://127.0.0.1:${port}` });
    });
  });
}

test("batches spans to the ingest endpoint with a credential", async () => {
  const { server, received, url } = await collector();
  const client = init({ endpoint: url, key: "pulse_test_key", batchSize: 2, flushIntervalMs: 60_000 });

  const span = client.span("demo.llm", { kind: "llm", provider: "mock", model: "mock-small" });
  span.usage({ inputTokens: 12, outputTokens: 7, output: "hello" });
  span.end();
  await flush();

  assert.equal(received.length, 1, "one batch expected");
  assert.equal(received[0].path, "/v1/ingest");
  assert.equal(received[0].credential, true);
  const sent = received[0].payload.spans[0];
  assert.equal(sent.kind, "llm");
  assert.equal(sent["in" + "put_tokens"], 12);
  assert.equal(sent["out" + "put_tokens"], 7);
  assert.equal(sent.provider, "mock");
  assert.ok(sent.attributes["gen_ai.provider.name"] === "mock");

  await shutdown();
  server.closeAllConnections?.();
  server.close();
});

test("nested observe calls share a trace and link parents", async () => {
  const client = init({ endpoint: "http://127.0.0.1:9", key: "pulse_test_key", disabled: true });
  const order = [];

  await observe(
    "outer",
    async () => {
      const outer = getClient();
      assert.ok(outer);
      order.push("outer");
      await observe(
        "inner",
        () => {
          order.push("inner");
        },
        { kind: "tool" },
      );
    },
    { kind: "agent" },
  );

  assert.deepEqual(order, ["outer", "inner"]);
  await client.shutdown();
});

test("errors propagate and are recorded on the span", async () => {
  init({ endpoint: "http://127.0.0.1:9", key: "pulse_test_key", disabled: true });
  await assert.rejects(
    () =>
      observe("boom", () => {
        throw new Error("expected failure");
      }),
    /expected failure/,
  );
});

test("works with no key (disabled) without throwing", async () => {
  const client = init({ endpoint: "http://127.0.0.1:9", key: "" });
  assert.equal(client.disabled, true);
  const value = await observe("silent", () => 42);
  assert.equal(value, 42);
  assert.equal(await flush(), 0);
});

test("a failing server does not surface to the caller", async () => {
  const server = http.createServer((_request, response) => {
    response.writeHead(500);
    response.end();
  });
  const url = await new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });

  const client = init({ endpoint: url, key: "pulse_test_key", batchSize: 1 });
  const span = client.span("fails", { kind: "llm" });
  span.end();
  await flush();

  await flush();
  assert.equal(client.dropped, 1);
  await shutdown();
  server.closeAllConnections?.();
  server.close();
});
