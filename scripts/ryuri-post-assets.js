// Expose each post's banner/wallpaper key to the browser so wallpaper.js can
// pick the matching obfuscated fragment set at runtime.
'use strict';

const escapeAttr = value => String(value).replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

let pageMap = null;

hexo.extend.filter.register('before_generate', () => {
  pageMap = null;
});

function buildMap() {
  if (pageMap) return pageMap;
  pageMap = new Map();
  hexo.locals.get('posts').forEach(post => {
    const banner = String(post.ryuri_banner || '').trim();
    const wallpaper = String(post.ryuri_wallpaper || '').trim();
    if (banner || wallpaper) pageMap.set(post.path, { banner, wallpaper });
  });
  return pageMap;
}

hexo.extend.filter.register('after_render:html', function (str, data) {
  if (!data || !data.path || !data.path.endsWith('.html')) return str;
  const value = buildMap().get(data.path.replace(/index\.html$/, ''));
  if (!value) return str;
  const metas = [];
  if (value.banner) metas.push('<meta name="ryuri-banner" content="' + escapeAttr(value.banner) + '">');
  if (value.wallpaper) metas.push('<meta name="ryuri-wallpaper" content="' + escapeAttr(value.wallpaper) + '">');
  if (!metas.length) return str;
  return str.replace('</head>', metas.join('') + '</head>');
});
