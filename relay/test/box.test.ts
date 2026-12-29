import { runDurableObjectAlarm, runInDurableObject } from "cloudflare:test";
import { env, exports } from "cloudflare:workers";
import { describe, expect, it } from "vitest";

const DAY_MS = 86_400_000;
const MB = 1_048_576;
const A = "a".repeat(32);
const B = "b".repeat(32);

async function mailbox() {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  const call = (method: string, path: string, token: string, body?: BodyInit) =>
    exports.default.fetch(`https://relay.test${path}`, {
      method,
      headers: { Authorization: `Bearer ${token}` },
      body,
    });
  const res = await call("POST", "/v1/mailboxes", "test-enroll-key", JSON.stringify({ mailbox_id: id }));
  const { token } = await res.json<{ token: string }>();
  const req = (method: string, sub: string, body?: BodyInit) => call(method, `/v1/m/${id}${sub}`, token, body);
  const list = async (to: string) => (await (await req("GET", `/box/${to}`)).json<{ ids: string[] }>()).ids;
  return { id, req, list, call, stub: env.MAILBOX.get(env.MAILBOX.idFromName(id)) };
}

type Box = Awaited<ReturnType<typeof mailbox>>;
const age = (box: Box, ms: number, where = "1") =>
  runInDurableObject(box.stub, (_, state) => {
    state.storage.sql.exec(`UPDATE box SET created_ms = ? WHERE ${where}`, Date.now() - ms);
  });

describe("box", () => {
  it("lists a transfer only once its manifest is there", async () => {
    const box = await mailbox();
    expect((await box.req("PUT", `/box/laptop/${A}/1`, "one")).status).toBe(201);
    expect(await box.list("laptop")).toEqual([]);
    const last = await box.req("PUT", `/box/laptop/${A}/0`, "manifest");
    expect(last.status).toBe(201);
    expect(await last.json()).toEqual({ listeners: 0 });
    expect(await box.list("laptop")).toEqual([A]);
    expect(await box.list("phone")).toEqual([]);
    const part = await box.req("GET", `/box/laptop/${A}/1`);
    expect(new TextDecoder().decode(await part.arrayBuffer())).toBe("one");
  });

  it("keeps the first copy of a repeated part", async () => {
    const box = await mailbox();
    await box.req("PUT", `/box/phone/${A}/1`, "first");
    expect((await box.req("PUT", `/box/phone/${A}/1`, "second")).status).toBe(200);
    const part = await box.req("GET", `/box/phone/${A}/1`);
    expect(new TextDecoder().decode(await part.arrayBuffer())).toBe("first");
  });

  it("deletes one transfer and leaves the others", async () => {
    const box = await mailbox();
    for (const id of [A, B]) await box.req("PUT", `/box/laptop/${id}/0`, "m");
    expect((await box.req("DELETE", `/box/laptop/${A}`)).status).toBe(204);
    expect(await box.list("laptop")).toEqual([B]);
    expect((await box.req("GET", `/box/laptop/${A}/0`)).status).toBe(404);
  });

  it("limits one part and the whole mailbox", async () => {
    const box = await mailbox();
    expect((await box.req("PUT", `/box/laptop/${A}/1`, new Uint8Array(MB + 1))).status).toBe(413);
    await box.req("PUT", `/box/laptop/${A}/1`, "x");
    await runInDurableObject(box.stub, (_, state) => {
      state.storage.sql.exec("UPDATE box SET size = ?", 500 * MB);
    });
    expect((await box.req("PUT", `/box/laptop/${A}/2`, "x")).status).toBe(507);
    expect((await box.req("PUT", `/box/laptop/${A}/1`, "x")).status).toBe(200);
  });

  it("expires whole transfers after 7 days, by their newest part", async () => {
    const box = await mailbox();
    for (const id of [A, B]) {
      await box.req("PUT", `/box/laptop/${id}/1`, "x");
      await box.req("PUT", `/box/laptop/${id}/0`, "m");
    }
    await age(box, 8 * DAY_MS, `id = '${A}' OR part = 1`);
    expect(await box.list("laptop")).toEqual([B]);
    expect(await runDurableObjectAlarm(box.stub)).toBe(true);
    expect((await box.req("GET", `/box/laptop/${A}/1`)).status).toBe(404);
    expect((await box.req("GET", `/box/laptop/${B}/1`)).status).toBe(200);
  });

  it("refuses bad paths and tokens", async () => {
    const box = await mailbox();
    for (const path of ["/box/tv", "/box/laptop/xyz/0", `/box/laptop/${A}/01`, `/box/laptop/${A}/10000`]) {
      expect((await box.req("GET", path)).status).toBe(404);
    }
    expect((await box.call("GET", `/v1/m/${box.id}/box/laptop`, "nope")).status).toBe(401);
  });
});
