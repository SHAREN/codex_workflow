import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";

const doc = await readFile(new URL("../codex_workflow/agent_lifecycle.md", import.meta.url), "utf8");
const example = doc.match(/```js\r?\n(async function runOnce[\s\S]*?)\r?\n```/);
assert.ok(example, "Code Mode example must be present");

function load(tools) {
  return new Function("tools", `${example[1]}\nreturn {runOnce, collectProcess};`)(tools);
}

// A long command starts once. Every subsequent call follows the same session.
{
  let starts = 0;
  const waits = [];
  const responses = [
    {session_id: 42, output: "middle"},
    {exit_code: 7, output: "failure"},
  ];
  const {runOnce} = load({
    async exec_command() { starts++; return {session_id: 42, output: "start"}; },
    async write_stdin(args) { waits.push(args); return responses.shift(); },
  });
  assert.deepEqual(await runOnce("example"), {
    state: "finished", exit_code: 7, output: ["start", "middle", "failure"],
  });
  assert.equal(starts, 1);
  assert.deepEqual(waits.map(w => [w.session_id, w.chars]), [[42, ""], [42, ""]]);
  assert.ok(waits.every(w => w.yield_time_ms >= 5000 && w.yield_time_ms <= 120000));
}

// Missing or failed tool results never trigger a second start.
for (const response of [{output: "incomplete"}, null]) {
  let starts = 0;
  const {runOnce} = load({
    async exec_command() { starts++; return response; },
    async write_stdin() { assert.fail("no session to wait on"); },
  });
  assert.equal((await runOnce("example")).state, "unknown");
  assert.equal(starts, 1);
}
{
  const {runOnce} = load({
    async exec_command() { return {session_id: 9, output: "start"}; },
    async write_stdin() { throw new Error("transport failed"); },
  });
  const result = await runOnce("example");
  assert.equal(result.state, "unknown");
  assert.equal(result.session_id, 9);
  assert.deepEqual(result.output, ["start"]);
}
for (const response of [null, {output: "partial"}]) {
  const {runOnce} = load({
    async exec_command() { return {session_id: 9, output: "start"}; },
    async write_stdin() { return response; },
  });
  const result = await runOnce("example");
  assert.equal(result.state, "unknown");
  assert.equal(result.session_id, 9);
}

// Input and budget boundaries pause the existing session.
for (const options of [{interactive: true}, {budgetMs: 0}]) {
  const {runOnce} = load({
    async exec_command() { return {session_id: 3, output: "prompt"}; },
    async write_stdin() { assert.fail("must pause"); },
  });
  assert.deepEqual(await runOnce("example", options), {
    state: "pending", session_id: 3, output: ["prompt"],
  });
}
{
  const {runOnce} = load({async exec_command() { return {exit_code: 0, output: "ok"}; }});
  assert.deepEqual(await runOnce("example"), {state: "finished", exit_code: 0, output: ["ok"]});
}
console.log("Process wait example passed");
