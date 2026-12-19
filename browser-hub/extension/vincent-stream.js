// Streaming + soft reveal for Vincent Ask (Notes/Vault parity).
// NDJSON deltas from /v1/rotator/ask/stream; typewriter fallback for non-stream asks.

(function (global) {
  const OPEN_TAGS = ["<think>", "<thinking>", "<thought>"];
  const CLOSE_TAGS = ["</think>", "</thinking>", "</thought>"];
  const MAX_TAG_LEN = Math.max(...OPEN_TAGS.concat(CLOSE_TAGS).map((t) => t.length));

  function findTag(haystack, tags, start) {
    let best = null;
    const lower = String(haystack || "").toLowerCase();
    for (const tag of tags) {
      const idx = lower.indexOf(tag.toLowerCase(), start || 0);
      if (idx < 0) continue;
      if (best === null || idx < best.index) best = { index: idx, length: tag.length };
    }
    return best;
  }

  function endsWithPartialTag(s) {
    const tail = String(s || "").slice(-MAX_TAG_LEN).toLowerCase();
    for (const tag of OPEN_TAGS.concat(CLOSE_TAGS)) {
      const t = tag.toLowerCase();
      for (let n = 1; n < t.length; n++) {
        if (tail.endsWith(t.slice(0, n))) return true;
      }
    }
    return false;
  }

  function createThinkingStreamParser() {
    let raw = "";
    let buffer = "";
    let phase = "answer";
    let thinking = "";
    let answer = "";
    let emittedThinking = 0;
    let emittedAnswer = 0;

    function takeDeltas() {
      const thinkingDelta = thinking.slice(emittedThinking);
      const answerDelta = answer.slice(emittedAnswer);
      emittedThinking = thinking.length;
      emittedAnswer = answer.length;
      return { thinkingDelta, answerDelta };
    }

    function drain(flushAll) {
      let guard = 0;
      while (buffer && guard < 10000) {
        guard += 1;
        if (phase === "answer") {
          const openHit = findTag(buffer, OPEN_TAGS);
          if (openHit) {
            answer += buffer.slice(0, openHit.index);
            buffer = buffer.slice(openHit.index + openHit.length);
            phase = "thinking";
            continue;
          }
          if (!flushAll && endsWithPartialTag(buffer)) {
            const keep = Math.min(MAX_TAG_LEN - 1, buffer.length);
            const emit = buffer.slice(0, buffer.length - keep);
            if (!emit) break;
            answer += emit;
            buffer = buffer.slice(emit.length);
            break;
          }
          answer += buffer;
          buffer = "";
          break;
        }
        const closeHit = findTag(buffer, CLOSE_TAGS);
        if (closeHit) {
          thinking += buffer.slice(0, closeHit.index);
          buffer = buffer.slice(closeHit.index + closeHit.length);
          phase = "answer";
          continue;
        }
        if (!flushAll && endsWithPartialTag(buffer)) {
          const keep = Math.min(MAX_TAG_LEN - 1, buffer.length);
          const emit = buffer.slice(0, buffer.length - keep);
          if (!emit) break;
          thinking += emit;
          buffer = buffer.slice(emit.length);
          break;
        }
        thinking += buffer;
        buffer = "";
        break;
      }
    }

    return {
      push(delta) {
        if (!delta) return { thinkingDelta: "", answerDelta: "" };
        raw += delta;
        buffer += delta;
        drain(false);
        return takeDeltas();
      },
      finish() {
        drain(true);
        const parseFn =
          typeof global.pcHubParseAssistantThinking === "function"
            ? global.pcHubParseAssistantThinking
            : null;
        const parsed = parseFn ? parseFn(raw) : { thinking: "", answer: raw, hadThinking: false };
        // Prefer live accumulation. Only fall back to full parse when the
        // stream buffers are both empty (e.g. orphan-close paste). Never let
        // an empty stream answer pick up single-fence leftover tag soup.
        const live = !!(thinking || answer);
        return {
          thinking: (live ? thinking : parsed.thinking || "").trim(),
          answer: (live ? answer : parsed.answer || "").trim(),
          hadThinking: !!(thinking || parsed.hadThinking),
          raw,
        };
      },
      snapshot() {
        return { thinking, answer, phase, raw };
      },
    };
  }

  /**
   * Soft typewriter: reveal `fullText` into onUpdate({thinking, answer}) then resolve.
   * Uses setTimeout (not only rAF) so jsdom / background tabs still progress.
   * Short replies finish in ~0.25–2.2s.
   */
  function revealTypewriter(fullText, onUpdate, opts) {
    const text = String(fullText || "");
    const o = opts || {};
    const minMs = Number(o.minMs) || 250;
    const maxMs = Number(o.maxMs) || 2200;
    if (!text) {
      if (typeof onUpdate === "function") onUpdate({ thinking: "", answer: "", done: true });
      return Promise.resolve({ thinking: "", answer: "", hadThinking: false });
    }
    const parser = createThinkingStreamParser();
    const targetMs = Math.min(maxMs, Math.max(minMs, text.length * 4));
    const started = performance.now();
    let i = 0;
    const schedule = (cb) => setTimeout(() => cb(performance.now()), 16);
    return new Promise((resolve) => {
      function tick(now) {
        const elapsed = now - started;
        const progress = Math.min(1, elapsed / targetMs);
        const want = Math.max(i + 1, Math.floor(text.length * progress));
        if (want > i) {
          parser.push(text.slice(i, want));
          i = want;
          const snap = parser.snapshot();
          if (typeof onUpdate === "function") {
            onUpdate({ thinking: snap.thinking, answer: snap.answer, done: false });
          }
        }
        if (i >= text.length) {
          const fin = parser.finish();
          if (typeof onUpdate === "function") {
            onUpdate({ thinking: fin.thinking, answer: fin.answer, done: true });
          }
          resolve(fin);
          return;
        }
        schedule(tick);
      }
      schedule(tick);
    });
  }

  global.pcHubCreateThinkingStreamParser = createThinkingStreamParser;
  global.pcHubRevealTypewriter = revealTypewriter;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { createThinkingStreamParser, revealTypewriter };
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
