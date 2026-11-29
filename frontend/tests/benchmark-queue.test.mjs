import assert from "node:assert/strict";
import test from "node:test";
import { runBenchmarkQueue } from "../src/benchmark/hooks.js";

/**
 * 用可控的 fetch 替身驱动真实 api.js + hooks.js，验证队列只在前端“确认”了
 * 上一个任务终态时才创建下一个任务。
 *
 * runBenchmarkQueue 内部复制传入的 items，因此断言以 onItem 回传的
 * 最新快照为准。
 */

const POLL = 1;

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function running(task_id, user_id = "u1") {
  return { task_id, user_id, status: "running", error: null };
}

function terminal(task_id, status, user_id = "u1") {
  return {
    task_id,
    user_id,
    status,
    error: status === "failed" ? { message: "模拟失败" } : null,
  };
}

/** 安装 fetch 替身；handler 返回 Response，或抛错模拟网络中断。 */
function mockFetch(t, handler, calls = []) {
  const original = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const path = String(input);
    const method = (init.method || "GET").toUpperCase();
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ method, path, body });
    return handler({ method, path, body });
  };
  t.after(() => {
    globalThis.fetch = original;
  });
  return calls;
}

function newItems(user_ids) {
  return user_ids.map((user_id) => ({
    user_id,
    status: "pending",
    task_id: null,
    detail: null,
    error: null,
  }));
}

/** 运行队列，并把 onItem 的最新快照按索引收集起来供断言使用。 */
async function runQueue({ onItem, ...options }) {
  const latest = new Map();
  const result = await runBenchmarkQueue({
    ...options,
    onItem: (index, item) => {
      latest.set(index, item);
      onItem?.(index, item);
    },
  });
  const items = (options.items || []).map((item, index) => latest.get(index) || item);
  return { result, items, item: (index) => items[index] };
}

const postsOf = (calls) => calls.filter((call) => call.method === "POST");

test("正常情况严格串行：上一个任务终态后才创建下一个", async (t) => {
  const timeline = [];
  let sequence = 0;
  const calls = mockFetch(t, ({ method, path, body }) => {
    if (method === "POST") {
      sequence += 1;
      timeline.push(`post:${body.user_id}`);
      return json({ task_id: `t${sequence}`, user_id: body.user_id, status: "running" });
    }
    const task_id = path.split("/").pop();
    timeline.push(`get:${task_id}:succeeded`);
    return json(terminal(task_id, "succeeded", `u${task_id.slice(1)}`));
  });

  const { result, items } = await runQueue({ items: newItems(["u1", "u2", "u3"]), pollInterval: POLL });

  assert.equal(result, "completed");
  assert.deepEqual(
    items.map((item) => item.status),
    ["succeeded", "succeeded", "succeeded"],
  );
  assert.deepEqual(
    postsOf(calls).map((call) => call.body.user_id),
    ["u1", "u2", "u3"],
  );
  // u2/u3 的创建必须发生在上一任务的终态确认之后。
  assert.ok(timeline.indexOf("post:u2") > timeline.indexOf("get:t1:succeeded"));
  assert.ok(timeline.indexOf("post:u3") > timeline.indexOf("get:t2:succeeded"));
});

test("GET 连续失败 3 次：进入 monitoring_lost，不再创建下一个任务", async (t) => {
  let gets = 0;
  const calls = mockFetch(t, ({ method }) => {
    if (method === "POST") return json({ task_id: "t1", user_id: "u1", status: "running" });
    gets += 1;
    return gets === 1 ? json(running("t1")) : json({ error: "服务暂时不可用" }, 500);
  });

  const statuses = [];
  const { result, item } = await runQueue({
    items: newItems(["u1", "u2"]),
    pollInterval: POLL,
    onStatus: (status) => statuses.push(status),
  });

  assert.equal(result, "monitoring_lost");
  assert.equal(item(0).status, "monitoring_lost");
  assert.equal(item(0).task_id, "t1");
  assert.equal(item(0).detail?.status, "running");
  assert.match(item(0).error, /可能仍在运行/);
  assert.equal(item(1).status, "pending");
  assert.equal(postsOf(calls).length, 1);
  assert.equal(gets, 4); // 1 次 running + 3 次失败
  assert.equal(statuses.at(-1), "monitoring_lost");
});

test("POST 网络错误：进入 create_unknown，不再创建下一个任务", async (t) => {
  const calls = mockFetch(t, () => {
    throw new TypeError("fetch failed");
  });

  const { result, item } = await runQueue({ items: newItems(["u1", "u2"]), pollInterval: POLL });

  assert.equal(result, "create_unknown");
  assert.equal(item(0).status, "create_unknown");
  assert.equal(item(0).task_id, null);
  assert.match(item(0).error, /无法确认/);
  assert.equal(item(1).status, "pending");
  assert.equal(calls.length, 1);
});

test("POST 5xx：同样视为结果不确定并暂停", async (t) => {
  const calls = mockFetch(t, () => json({ error: "网关错误" }, 503));

  const { result, item } = await runQueue({ items: newItems(["u1", "u2"]), pollInterval: POLL });

  assert.equal(result, "create_unknown");
  assert.equal(item(0).status, "create_unknown");
  assert.equal(calls.length, 1);
});

test("POST 408/499：4xx 但无法证明未创建，按不确定暂停", async (t) => {
  const calls = mockFetch(t, () => json({ error: "请求超时" }, 408));

  const { result, item } = await runQueue({ items: newItems(["u1", "u2"]), pollInterval: POLL });

  assert.equal(result, "create_unknown");
  assert.equal(item(0).status, "create_unknown");
  assert.equal(calls.length, 1);
});

test("POST 明确 4xx 拒绝：记录 create_failed 后继续下一个", async (t) => {
  let posts = 0;
  const calls = mockFetch(t, ({ method, path }) => {
    if (method === "POST") {
      posts += 1;
      if (posts === 1) return json({ error: "user_id 不存在" }, 404);
      return json({ task_id: "t2", user_id: "u2", status: "running" });
    }
    return json(terminal("t2", "succeeded", "u2"));
  });

  const { result, item } = await runQueue({ items: newItems(["u1", "u2"]), pollInterval: POLL });

  assert.equal(result, "completed");
  assert.equal(item(0).status, "create_failed");
  assert.match(item(0).error, /user_id 不存在/);
  assert.equal(item(1).status, "succeeded");
  assert.equal(posts, 2);
  assert.deepEqual(
    postsOf(calls).map((call) => call.body.user_id),
    ["u1", "u2"],
  );
});

test("监控恢复：确认原任务终态后才创建下一个", async (t) => {
  let gets = 0;
  const calls = mockFetch(t, ({ method, path }) => {
    if (method === "POST") return json({ task_id: "t2", user_id: "u2", status: "running" });
    gets += 1;
    if (path.endsWith("/t1")) {
      return gets === 1 ? json(running("t1")) : json(terminal("t1", "succeeded"));
    }
    return json(terminal("t2", "succeeded", "u2"));
  });

  const items = newItems(["u1", "u2"]);
  items[0] = {
    ...items[0],
    status: "monitoring_lost",
    task_id: "t1",
    detail: running("t1"),
    error: "连续查询失败",
  };

  const { result, item } = await runQueue({
    items,
    startIndex: 0,
    resume: true,
    pollInterval: POLL,
  });

  assert.equal(result, "completed");
  assert.deepEqual(
    postsOf(calls).map((call) => call.body.user_id),
    ["u2"],
  );
  assert.equal(item(0).status, "succeeded");
  assert.equal(item(1).status, "succeeded");
});

test("停止后续调度：当前任务结束，后续不创建", async (t) => {
  const calls = mockFetch(t, ({ method, path }) => {
    if (method === "POST") return json({ task_id: "t1", user_id: "u1", status: "running" });
    return json(terminal(path.split("/").pop(), "succeeded"));
  });

  let stop = false;
  const statuses = [];
  const { result, item } = await runQueue({
    items: newItems(["u1", "u2"]),
    pollInterval: POLL,
    shouldStop: () => stop,
    onItem: (index, value) => {
      if (index === 0 && value.status === "succeeded") stop = true;
    },
    onStatus: (status) => statuses.push(status),
  });

  assert.equal(result, "stopped");
  assert.equal(item(0).status, "succeeded");
  assert.equal(item(1).status, "pending");
  assert.equal(postsOf(calls).length, 1);
  assert.equal(statuses.at(-1), "stopped");
});

test("已确认失败的任务记录后继续下一个", async (t) => {
  let posts = 0;
  const calls = mockFetch(t, ({ method, path }) => {
    if (method === "POST") {
      posts += 1;
      return json({ task_id: `t${posts}`, user_id: `u${posts}`, status: "running" });
    }
    const task_id = path.split("/").pop();
    return json(terminal(task_id, task_id === "t1" ? "failed" : "succeeded", `u${task_id.slice(1)}`));
  });

  const { result, item } = await runQueue({ items: newItems(["u1", "u2"]), pollInterval: POLL });

  assert.equal(result, "completed");
  assert.equal(item(0).status, "failed");
  assert.match(item(0).error, /模拟失败/);
  assert.equal(item(1).status, "succeeded");
  assert.equal(postsOf(calls).length, 2);
});

test("中断前端轮询返回 aborted，且不创建后续任务", async (t) => {
  const controller = new AbortController();
  const calls = mockFetch(t, ({ method }) => {
    if (method === "POST") return json({ task_id: "t1", user_id: "u1", status: "running" });
    controller.abort();
    return json(running("t1"));
  });

  const { result, item } = await runQueue({
    items: newItems(["u1", "u2"]),
    pollInterval: POLL,
    signal: controller.signal,
  });

  assert.equal(result, "aborted");
  assert.equal(item(1).status, "pending");
  assert.equal(postsOf(calls).length, 1);
});
