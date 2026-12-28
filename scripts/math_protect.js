'use strict';

// Protect TeX before Markdown runs.
//
// hexo-renderer-marked applies CommonMark backslash escapes and HTML-escapes
// text it re-parses, so `\[ ... \]` loses its delimiters, `\\` row breaks
// collapse, and a quote inside inline math turns into `&#39;`. Existing posts
// are also written in a "doubled" style (`\\( ... \\)`) because that is what
// Markdown traditionally needs.
//
// The fix: replace every math region with an empty <script> carrying a Base64
// payload. Base64 survives Markdown untouched, so no character in the TeX can
// be escaped. after_post_render decodes the payload back into raw TeX, and the
// theme's MathJax partial turns those nodes into $...$ / $$...$$ text.
const CODE_SPLIT = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/g;

function halveBackslashes(text) {
  return text.replace(/\\+/g, (run) => {
    if (run.length === 1) return run;
    return '\\'.repeat(Math.max(1, Math.floor(run.length / 2)));
  });
}

function toScript(body, display) {
  const payload = Buffer.from(String(body), 'utf8').toString('base64');
  const type = display ? 'math/tex; mode=display' : 'math/tex';
  return `<script type="${type}" data-hexo-tex="${payload}"></script>`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function safeDecode(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

function transformChunk(chunk) {
  return chunk
    .replace(/\$\$([\s\S]+?)\$\$/g, (match, body) => toScript(body.trim(), true))
    .replace(/\\\\\[([\s\S]+?)\\\\\]/g, (match, body) => toScript(halveBackslashes(body).trim(), true))
    .replace(/\\\\\(([\s\S]+?)\\\\\)/g, (match, body) => toScript(halveBackslashes(body).trim(), false))
    .replace(/\\\[([\s\S]+?)\\\]/g, (match, body) => toScript(body.trim(), true))
    .replace(/\\\(([\s\S]+?)\\\)/g, (match, body) => toScript(body.trim(), false))
    .replace(/(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$(?!\$)/g, (match, body) => {
      const trimmed = body.trim();
      return trimmed ? toScript(trimmed, false) : match;
    });
}

function protectMath(content) {
  const parts = String(content).split(CODE_SPLIT);
  return parts
    .map((part, index) => (index % 2 ? part : transformChunk(part)))
    .join('');
}

function decodeScripts(html) {
  return String(html).replace(
    /<script type="math\/tex(; mode=display)?" data-hexo-tex="([A-Za-z0-9+/=]+)">\s*<\/script>/g,
    (match, display, payload) => {
      const tex = Buffer.from(payload, 'base64')
        .toString('utf8')
        .replace(/<\/script/gi, '<\\/script');
      return `<script type="math/tex${display || ''}">${tex}</script>`;
    }
  );
}

hexo.extend.filter.register('before_post_render', function (data) {
  if (typeof data.content !== 'string') return data;
  if (!data.content.includes('$') && !data.content.includes('\\')) return data;
  data.content = protectMath(data.content);
  return data;
}, 5);

hexo.extend.filter.register('after_post_render', function (data) {
  if (typeof data.content === 'string') data.content = decodeScripts(data.content);
  if (typeof data.excerpt === 'string') data.excerpt = decodeScripts(data.excerpt);
  return data;
}, 5);

hexo.extend.filter.register('after_render:html', function (str) {
  if (!str.includes('id="card-toc"') || !str.includes('<script type="math/tex')) return str;
  const articleMatch = /<article[^>]*id="article-container"[^>]*>([\s\S]*?)<\/article>/i.exec(str);
  if (!articleMatch) return str;

  const headingMap = new Map();
  const headingRe = /<h([1-6])\s+id="([^"]+)"[^>]*>([\s\S]*?)<\/h\1>/gi;
  let match;
  while ((match = headingRe.exec(articleMatch[1])) !== null) {
    const rawInner = match[3];
    if (!rawInner.includes('<script type="math/tex')) continue;
    const textWithMath = rawInner
      .replace(/<a class="headerlink"[\s\S]*?<\/a>/gi, '')
      .replace(/<script type="math\/tex(?:; mode=display)?">([\s\S]*?)<\/script>/gi, (m, tex) => `$${escapeHtml(tex.trim())}$`)
      .replace(/<[^>]+>/g, '')
      .trim();
    if (textWithMath) headingMap.set(match[2], textWithMath);
  }
  if (!headingMap.size) return str;

  const tocStart = str.indexOf('id="card-toc"');
  const tocEnd = str.indexOf('</div></div>', tocStart);
  if (tocStart === -1 || tocEnd === -1) return str;

  const tocSlice = str.slice(tocStart, tocEnd);
  const updatedToc = tocSlice.replace(
    /(<a class="toc-link" href="#([^"]+)"[^>]*>[\s\S]*?<span class="toc-text">)([\s\S]*?)(<\/span>)/gi,
    (full, prefix, encodedId, existing, suffix) => {
      const replacement = headingMap.get(safeDecode(encodedId)) || headingMap.get(encodedId);
      return replacement ? `${prefix}${replacement}${suffix}` : full;
    }
  );
  return str.slice(0, tocStart) + updatedToc + str.slice(tocEnd);
});
