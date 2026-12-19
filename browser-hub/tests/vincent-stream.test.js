const assert = require("node:assert/strict");
const path = require("node:path");
const { createThinkingStreamParser, revealTypewriter } = require(path.join(
  __dirname,
  "..",
  "extension",
  "vincent-stream.js"
));

const p = createThinkingStreamParser();
p.push("Hello ");
p.push("<think>secret plan");
p.push("</think>\nAnswer here");
const fin = p.finish();
assert.match(fin.thinking, /secret plan/);
assert.match(fin.answer, /Hello/);
assert.match(fin.answer, /Answer here/);
assert.equal(fin.hadThinking, true);

// Per-delta reasoning wraps (Featherless/Qwen) must coalesce — not leave
// leftover `<think>` soup in the answer after finish().
const multi = createThinkingStreamParser();
multi.push("<think>Okay</think>");
multi.push("<think>,</think>");
multi.push("<think> user</think>");
multi.push("\n\n# PowerPlayer\nNice copy.");
const multiFin = multi.finish();
assert.match(multiFin.thinking, /Okay/);
assert.match(multiFin.thinking, /user/);
assert.doesNotMatch(multiFin.thinking, /<think>/);
assert.doesNotMatch(multiFin.answer, /<think>/);
assert.match(multiFin.answer, /PowerPlayer/);
assert.equal(multiFin.hadThinking, true);

(async () => {
  const updates = [];
  const r = await revealTypewriter("abc def ghi", (u) => updates.push(u.answer), { minMs: 50, maxMs: 120 });
  assert.ok(updates.length >= 2);
  assert.equal(r.answer, "abc def ghi");
  console.log("vincent-stream.test.js: ok");
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
