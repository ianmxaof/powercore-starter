// Keep in sync with pcHubLooksIncompleteReply in extension/gallery.js
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");

function pcHubLooksIncompleteReply(text) {
  const t = String(text || "").trim();
  if (t.length < 24) return false;
  if (
    /^##\s+(Features & stack|Aesthetic harvest|Repo trust|Docs vs code|Silent-fail|Vincent toolbox)/m.test(
      t
    )
  ) {
    return false;
  }
  const fences = t.match(/```/g);
  if (fences && fences.length % 2 === 1) return true;
  const bolds = t.match(/\*\*/g);
  if (bolds && bolds.length % 2 === 1) return true;
  const lastLine = (t.split(/\n/).pop() || "").trim();
  if (/\([^)]*$/.test(lastLine) && /\([^)\n]{8,}$/.test(lastLine)) return true;
  return false;
}

describe("pcHubLooksIncompleteReply", () => {
  it("does not false-flag a complete feature-scan report", () => {
    const sample = `## Features & stack

**Page:** https://drload.com/
**Pack:** \`drload-com\`

### Public stack signals
- **Cloudflare** (cdn) — \`cdnjs.cloudflare\`

### Live network hosts
_Live capture not attached — HTML heuristics only._

_Hosts/paths from HTML + live tab network — not secrets. Live API keys are never copied or saved._`;
    assert.equal(pcHubLooksIncompleteReply(sample), false);
  });

  it("flags odd bold markers on freeform chat", () => {
    assert.equal(pcHubLooksIncompleteReply("Here is a thought about **something unfinished"), true);
  });

  it("flags unclosed fence", () => {
    assert.equal(pcHubLooksIncompleteReply("Intro\n\n```js\nconst x = 1;\n"), true);
  });
});
