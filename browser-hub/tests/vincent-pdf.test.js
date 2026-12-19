const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const {
  isPdfFile,
  chunkPdfText,
  buildAskUserContentFromPdf,
  wantsPdfSummarize,
  buildPdfMapPrompt,
  buildPdfReducePrompt,
  PDF_CHUNK_CHARS,
} = require(path.join(__dirname, "..", "extension", "vincent-pdf.js"));

const { pageTextFromContent } = require(path.join(
  __dirname,
  "..",
  "extension",
  "vincent-pdf-extract.js"
));

test("isPdfFile accepts application/pdf and .pdf names", () => {
  assert.equal(isPdfFile({ type: "application/pdf", name: "a.bin" }), true);
  assert.equal(isPdfFile({ type: "", name: "notes.PDF" }), true);
  assert.equal(isPdfFile({ type: "image/png", name: "a.png" }), false);
  assert.equal(isPdfFile(null), false);
});

test("chunkPdfText splits on char budget and keeps page markers", () => {
  assert.ok(PDF_CHUNK_CHARS >= 8000);
  const pages = [];
  for (let i = 1; i <= 5; i++) {
    pages.push({ page: i, text: ("word ".repeat(600) + `\nPAGE${i}\n`).repeat(2) });
  }
  const chunks = chunkPdfText(pages, { maxChars: 3500 });
  assert.ok(chunks.length >= 2);
  assert.match(chunks[0].text, /\[Page /);
  assert.equal(chunks[0].fromPage, 1);
  assert.ok(chunks[chunks.length - 1].toPage >= chunks[0].toPage);
});

test("chunkPdfText empty pages yields empty list", () => {
  assert.deepEqual(chunkPdfText([]), []);
  assert.deepEqual(chunkPdfText([{ page: 1, text: "   " }]), []);
});

test("buildAskUserContentFromPdf embeds excerpt and truncation note", () => {
  const body = buildAskUserContentFromPdf({
    text: "Summarize please",
    pdf: { name: "guide.pdf", pageCount: 12, text: "Hello world ".repeat(100) },
    maxChars: 80,
  });
  assert.equal(typeof body, "string");
  assert.match(body, /Summarize please/);
  assert.match(body, /guide\.pdf/);
  assert.match(body, /\[PDF excerpt/);
  assert.match(body, /truncated/i);
});

test("wantsPdfSummarize detects summarize intent and empty+pdf default", () => {
  assert.equal(wantsPdfSummarize("summarize this pdf"), true);
  assert.equal(wantsPdfSummarize("give me an overview of the document"), true);
  assert.equal(wantsPdfSummarize("what color is the logo?"), false);
  assert.equal(wantsPdfSummarize("", { hasPdf: true }), true);
});

test("pageTextFromContent joins strings and respects hasEOL", () => {
  const text = pageTextFromContent({
    items: [
      { str: "Hello" },
      { str: "world", hasEOL: true },
      { str: "Next" },
    ],
  });
  assert.match(text, /Hello world/);
  assert.match(text, /Next/);
});

test("map and reduce prompts name page ranges", () => {
  const map = buildPdfMapPrompt({
    name: "doc.pdf",
    fromPage: 1,
    toPage: 10,
    chunkIndex: 0,
    chunkTotal: 3,
    text: "Section body",
  });
  assert.match(map, /pages 1–10/);
  assert.match(map, /chunk 1\/3/i);
  assert.match(map, /Section body/);

  const reduce = buildPdfReducePrompt({
    name: "doc.pdf",
    pageCount: 100,
    sectionSummaries: ["Part A", "Part B"],
  });
  assert.match(reduce, /100 pages/);
  assert.match(reduce, /Part A/);
  assert.match(reduce, /overall summary/i);
});
