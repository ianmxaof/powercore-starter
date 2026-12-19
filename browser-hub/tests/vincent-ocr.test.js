const assert = require("node:assert/strict");
const path = require("node:path");
const { normalizeOcrText } = require(path.join(__dirname, "..", "extension", "vincent-ocr.js"));

assert.equal(normalizeOcrText("  a  \n\n\n  b  "), "a\n\nb");
assert.equal(normalizeOcrText(""), "");

console.log("vincent-ocr.test.js: ok");
