'use strict';

// Small HTML polish: lazy-load in-post images (even on cached db.json renders)
// and add navigation CTAs to 404.
const ERROR_ACTIONS_HTML =
  '<div class="error-actions">' +
  '<a class="error-home-btn" href="/"><i class="fas fa-home" aria-hidden="true"></i><span>返回首页</span></a>' +
  '<button class="error-search-btn" type="button"><i class="fas fa-search" aria-hidden="true"></i><span>搜索文章</span></button>' +
  '</div>';

function addLazyAttrs(html) {
  return html.replace(/<img\b([^>]*?)(\s*\/?)>/gi, (match, attrs, closing) => {
    let next = attrs;
    if (!/\bloading\s*=/i.test(next)) next += ' loading="lazy"';
    if (!/\bdecoding\s*=/i.test(next)) next += ' decoding="async"';
    return `<img${next}${closing}>`;
  });
}

hexo.extend.filter.register('after_render:html', function (str, data) {
  let out = str;
  if (data && data.path === '404.html' && !out.includes('class="error-actions"')) {
    out = out.replace(
      /(<div class="error_subtitle">[\s\S]*?<\/div>)/i,
      `$1${ERROR_ACTIONS_HTML}`
    );
  }

  if (out.includes('id="article-container"') && !out.includes('class="profile-page"')) {
    out = out.replace(
      /(<article[^>]*id="article-container"[^>]*>)([\s\S]*?)(<\/article>)/i,
      (match, open, body, close) => (body.includes('<img') ? `${open}${addLazyAttrs(body)}${close}` : match)
    );
  }
  return out;
});
