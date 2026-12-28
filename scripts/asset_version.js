'use strict';

// Append an 8-character content hash to custom CSS/JS URLs so updates bust
// browser and CDN caches automatically without manual query bumps.
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const TRACKED_ASSETS = [
  ['/css/vtuber.css', 'css/vtuber.css'],
  ['/js/vtuber.js', 'js/vtuber.js'],
  ['/js/wallpaper.js', 'js/wallpaper.js'],
];

let hashMap = new Map();

function computeHashes(sourceDir) {
  const next = new Map();
  for (const [urlPath, relPath] of TRACKED_ASSETS) {
    const filePath = path.join(sourceDir, relPath);
    if (!fs.existsSync(filePath)) continue;
    const digest = crypto.createHash('sha1').update(fs.readFileSync(filePath)).digest('hex').slice(0, 8);
    next.set(urlPath, digest);
  }
  return next;
}

hexo.extend.filter.register('before_generate', function () {
  hashMap = computeHashes(this.source_dir);
});

hexo.extend.filter.register('after_render:html', function (str) {
  if (!hashMap.size) hashMap = computeHashes(this.source_dir);
  return str.replace(
    /(href|src)="(\/(?:css\/vtuber\.css|js\/vtuber\.js|js\/wallpaper\.js))(?:\?v=[^"]*)?"/g,
    (match, attr, assetUrl) => {
      const hash = hashMap.get(assetUrl);
      return hash ? `${attr}="${assetUrl}?v=${hash}"` : match;
    }
  );
});
