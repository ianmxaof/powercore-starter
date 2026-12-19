/**
 * PowerCore Hub — shared markdown subset.
 * Loaded by gallery.html. No third-party MD CDN.
 * Every text run goes through pcHubEscapeHtml before DOM tags.
 */
(function (global) {
  function pcHubEscapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function pcHubSafeHttpUrl(raw) {
    const s = String(raw || "").trim();
    if (!s) return null;
    try {
      const u = new URL(s);
      if (u.protocol !== "http:" && u.protocol !== "https:") return null;
      return u.href;
    } catch {
      return null;
    }
  }

  function pcHubSplitBareUrl(url) {
    const trailChars = ".,;:!?)'\"";
    let body = String(url || "");
    let trail = "";
    while (body && trailChars.includes(body[body.length - 1])) {
      trail = body[body.length - 1] + trail;
      body = body.slice(0, -1);
    }
    return { body, trail };
  }

  function pcHubAnchor(href, label) {
    const safe = pcHubSafeHttpUrl(href);
    if (!safe) return pcHubEscapeHtml(label || href || "");
    const text = label && String(label).trim() ? label : safe;
    return `<a class="pc-md-link" href="${pcHubEscapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${pcHubEscapeHtml(text)}</a>`;
  }

  function pcHubRenderMarkdownInline(line) {
    let out = "";
    let pos = 0;
    const re =
      /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s<>"')\]]+)|\*\*(.+?)\*\*|`([^`]+)`|\*(.+?)\*|(?<![A-Za-z0-9_])_(.+?)_(?![A-Za-z0-9_])/g;
    let m;
    while ((m = re.exec(line))) {
      if (m.index > pos) out += pcHubEscapeHtml(line.slice(pos, m.index));
      if (m[1] !== undefined) out += pcHubAnchor(m[2], m[1]);
      else if (m[3] !== undefined) {
        const { body, trail } = pcHubSplitBareUrl(m[3]);
        out += pcHubAnchor(body, body);
        if (trail) out += pcHubEscapeHtml(trail);
      } else if (m[4] !== undefined) out += `<strong>${pcHubEscapeHtml(m[4])}</strong>`;
      else if (m[5] !== undefined) out += `<code>${pcHubEscapeHtml(m[5])}</code>`;
      else if (m[6] !== undefined) out += `<em>${pcHubEscapeHtml(m[6])}</em>`;
      else if (m[7] !== undefined) out += `<em>${pcHubEscapeHtml(m[7])}</em>`;
      pos = re.lastIndex;
    }
    if (pos < line.length) out += pcHubEscapeHtml(line.slice(pos));
    return out;
  }

  function pcHubLooksLikeTableRow(line) {
    const s = String(line || "").trim();
    if (!s.includes("|")) return false;
    if (/^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(s)) return false;
    return pcHubSplitTableCells(s).length >= 2;
  }

  function pcHubSplitTableCells(line) {
    let s = String(line || "").trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  }

  function pcHubRenderMarkdownSubset(text) {
    const raw = String(text == null ? "" : text);
    if (!raw.trim()) return "";
    const lines = raw.split("\n");
    const out = [];
    let i = 0;
    let listBuffer = null;
    let listKind = null;

    function flushList() {
      if (listBuffer && listBuffer.length) {
        const tag = listKind === "ol" ? "ol" : "ul";
        out.push(`<${tag} class="pc-md-list">${listBuffer.join("")}</${tag}>`);
      }
      listBuffer = null;
      listKind = null;
    }

    function pushListItem(kind, html) {
      if (listKind && listKind !== kind) flushList();
      if (!listBuffer) {
        listBuffer = [];
        listKind = kind;
      }
      listBuffer.push(`<li>${html}</li>`);
    }

    while (i < lines.length) {
      const line = lines[i];
      const stripped = line.trim();

      const fenceOpen = /^```(\S*)\s*$/.exec(stripped);
      if (fenceOpen) {
        flushList();
        const lang = String(fenceOpen[1] || "").toLowerCase();
        i += 1;
        const block = [];
        while (i < lines.length && lines[i].trim() !== "```") {
          block.push(lines[i]);
          i += 1;
        }
        if (i < lines.length) i += 1;
        const body = pcHubEscapeHtml(block.join("\n"));
        if (lang === "mermaid") {
          // Source stays escaped text; mermaid-render.js draws SVG after paint (gallery only).
          out.push(
            `<div class="pc-md-mermaid-wrap"><pre class="pc-md-mermaid">${body}</pre>` +
              `<p class="pc-md-mermaid-live"><a class="pc-md-link" href="https://mermaid.live/" target="_blank" rel="noopener noreferrer">Open in Mermaid Live</a></p></div>`
          );
        } else {
          out.push(`<pre class="pc-md-code-block"><code>${body}</code></pre>`);
        }
        continue;
      }

      if (
        i + 1 < lines.length &&
        pcHubLooksLikeTableRow(line) &&
        /^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(lines[i + 1].trim())
      ) {
        flushList();
        const rows = [pcHubSplitTableCells(line)];
        i += 2;
        while (i < lines.length && pcHubLooksLikeTableRow(lines[i])) {
          rows.push(pcHubSplitTableCells(lines[i]));
          i += 1;
        }
        const head = rows[0] || [];
        const body = rows.slice(1);
        const th = head.map((c) => `<th>${pcHubRenderMarkdownInline(c)}</th>`).join("");
        const trs = body
          .map((r) => `<tr>${r.map((c) => `<td>${pcHubRenderMarkdownInline(c)}</td>`).join("")}</tr>`)
          .join("");
        out.push(
          `<div class="pc-md-table-wrap"><table class="pc-md-table"><thead><tr>${th}</tr></thead><tbody>${trs}</tbody></table></div>`
        );
        continue;
      }

      const heading = /^(#{1,3})\s+(.*)$/.exec(line);
      if (heading) {
        flushList();
        out.push(`<div class="pc-md-h${heading[1].length}">${pcHubRenderMarkdownInline(heading[2])}</div>`);
        i += 1;
        continue;
      }

      const quote = /^>\s?(.*)$/.exec(line);
      if (quote) {
        flushList();
        const qParts = [];
        while (i < lines.length) {
          const qm = /^>\s?(.*)$/.exec(lines[i]);
          if (!qm) break;
          qParts.push(pcHubRenderMarkdownInline(qm[1]));
          i += 1;
        }
        out.push(`<blockquote class="pc-md-quote">${qParts.join("<br>")}</blockquote>`);
        continue;
      }

      const listItem = /^[-*]\s+(.*)$/.exec(line);
      if (listItem) {
        pushListItem("ul", pcHubRenderMarkdownInline(listItem[1]));
        i += 1;
        continue;
      }

      const olistItem = /^(\d+)\.\s+(.*)$/.exec(line);
      if (olistItem) {
        pushListItem("ol", pcHubRenderMarkdownInline(olistItem[2]));
        i += 1;
        continue;
      }

      flushList();
      if (stripped === "") {
        i += 1;
        continue;
      }

      const para = [pcHubRenderMarkdownInline(line)];
      i += 1;
      while (i < lines.length) {
        const next = lines[i];
        const nextStrip = next.trim();
        if (nextStrip === "") break;
        if (/^```(\S*)\s*$/.test(nextStrip)) break;
        if (/^(#{1,3})\s+/.test(next)) break;
        if (/^>\s?/.test(next)) break;
        if (/^[-*]\s+/.test(next)) break;
        if (/^\d+\.\s+/.test(next)) break;
        if (
          i + 1 < lines.length &&
          pcHubLooksLikeTableRow(next) &&
          /^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(lines[i + 1].trim())
        ) {
          break;
        }
        para.push(pcHubRenderMarkdownInline(next));
        i += 1;
      }
      out.push(`<p class="pc-md-p">${para.join("<br>")}</p>`);
    }
    flushList();
    return out.join("");
  }

  global.pcHubEscapeHtml = pcHubEscapeHtml;
  global.pcHubSafeHttpUrl = pcHubSafeHttpUrl;
  global.pcHubSplitBareUrl = pcHubSplitBareUrl;
  global.pcHubAnchor = pcHubAnchor;
  global.pcHubRenderMarkdownInline = pcHubRenderMarkdownInline;
  global.pcHubLooksLikeTableRow = pcHubLooksLikeTableRow;
  global.pcHubSplitTableCells = pcHubSplitTableCells;
  global.pcHubRenderMarkdownSubset = pcHubRenderMarkdownSubset;
})(typeof window !== "undefined" ? window : globalThis);
