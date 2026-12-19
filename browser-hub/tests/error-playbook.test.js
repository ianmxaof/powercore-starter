const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function load() {
  const src = fs.readFileSync(
    path.join(__dirname, "..", "extension", "vincent-error-playbook.js"),
    "utf8"
  );
  const sandbox = { console };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.runInNewContext(src, sandbox);
  return sandbox;
}

describe("vincent error playbook", () => {
  it("classifies featherless 429 as rate_limit with actions", () => {
    const g = load();
    const pb = g.pcHubAskPlaybookFor("all hops failed", [
      "featherless rate_limit (429): backing off 3.1s, retrying once",
      "featherless failed: HTTPStatusError: Client error '429 Too Many Requests'",
    ]);
    assert.equal(pb.id, "rate_limit");
    assert.equal(pb.provider, "featherless");
    assert.match(pb.title, /Rate limited/i);
    assert.ok(pb.actions.some((a) => /Auto/i.test(a)));
    const text = g.pcHubFormatAskPlaybook(pb);
    assert.match(text, /What to do:/);
  });

  it("prefers server playbook object when present", () => {
    const g = load();
    const pb = g.pcHubResolveAskPlaybook({
      error: "raw",
      playbook: {
        id: "fallback_off",
        title: "Fixed route failed (no Auto fallback)",
        message: "Turn fallback on.",
        actions: ["Enable fallback"],
      },
    });
    assert.equal(pb.id, "fallback_off");
  });

  it("actuate_step_failed classifies as other (Hub must soft-present log instead)", () => {
    const g = load();
    const pb = g.pcHubAskPlaybookFor("actuate_step_failed", []);
    assert.equal(pb.id, "other");
    assert.match(pb.message, /actuate_step_failed/);
  });
});
