/* RyuriHime · small, dependency-free theme effects */
(function () {
  'use strict';

  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const OPACITY_KEY = 'ryuri.pageOpacity';
  const OPACITY_DEFAULT = 90;

  function ready(fn) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', fn, { once: true });
    } else {
      fn();
    }
  }

  function setupReveal() {
    const items = Array.from(document.querySelectorAll('.recent-post-item, #aside-content .card-widget'));
    if (!items.length) return;

    if (reduceMotion || !('IntersectionObserver' in window)) {
      items.forEach((el) => el.classList.add('is-visible'));
      return;
    }

    const fold = window.innerHeight * 0.95;
    const deferred = [];
    items.forEach((el) => {
      if (el.getBoundingClientRect().top <= fold) {
        el.classList.add('is-visible');
      } else {
        deferred.push(el);
      }
    });
    if (!deferred.length) return;

    document.documentElement.classList.add('vtuber-js');
    deferred.forEach((el, index) => {
      el.style.setProperty('--reveal-delay', `${Math.min(index, 6) * 40}ms`);
    });

    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          io.unobserve(entry.target);
        }
      });
    }, { rootMargin: '0px 0px -6% 0px', threshold: 0.05 });

    deferred.forEach((el) => io.observe(el));
    window.setTimeout(() => {
      deferred.forEach((el) => el.classList.add('is-visible'));
    }, 1000);
  }

  function setupExternalLinks() {
    document.querySelectorAll('#article-container a[href^="http"]').forEach((a) => {
      if (a.hostname && a.hostname !== window.location.hostname) {
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
      }
    });
  }

  function setupAdminEntry() {
    const local = ['127.0.0.1', 'localhost'].includes(window.location.hostname);
    if (!local || document.querySelector('.vtuber-admin-entry')) return null;
    const link = document.createElement('a');
    link.className = 'vtuber-admin-entry';
    link.href = 'http://127.0.0.1:4010';
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = '写作后台';
    document.body.appendChild(link);
    return link;
  }

  function applyPageOpacity(value) {
    const parsed = Number(value);
    const pct = Math.min(100, Math.max(40, Math.round(Number.isFinite(parsed) ? parsed : OPACITY_DEFAULT)));
    document.documentElement.style.setProperty('--ui-page-alpha', (pct / 100).toFixed(2));
    document.querySelectorAll('.vtuber-opacity-value').forEach((el) => {
      el.textContent = `${pct}%`;
    });
    document.querySelectorAll('.vtuber-opacity-input').forEach((el) => {
      if (Number(el.value) !== pct) el.value = String(pct);
    });
    return pct;
  }

  let opacityEventsReady = false;

  function setupPageOpacity() {
    let wrap = document.querySelector('.vtuber-opacity');
    if (!wrap) {
      let saved = OPACITY_DEFAULT;
      try {
        const raw = window.localStorage.getItem(OPACITY_KEY);
        if (raw !== null) saved = Number(raw);
      } catch (e) { /* storage may be unavailable */ }

      wrap = document.createElement('div');
      wrap.className = 'vtuber-opacity';
      wrap.innerHTML = [
        '<button class="vtuber-opacity-toggle" type="button" aria-expanded="false">',
        '<i class="fa-solid fa-circle-half-stroke" aria-hidden="true"></i>',
        '<span>卡片</span><b class="vtuber-opacity-value"></b>',
        '</button>',
        '<div class="vtuber-opacity-panel" role="group" aria-label="卡片不透明度">',
        '<div class="vtuber-opacity-head">',
        '<span>卡片不透明度</span>',
        '<b class="vtuber-opacity-value"></b>',
        '<button class="vtuber-opacity-reset" type="button">重置</button>',
        '</div>',
        '<input class="vtuber-opacity-input" type="range" min="40" max="100" step="1" aria-label="调整卡片不透明度">',
        '<div class="vtuber-opacity-foot"><span>透</span><span>实</span></div>',
        '</div>',
      ].join('');

      const toggle = wrap.querySelector('.vtuber-opacity-toggle');
      const input = wrap.querySelector('.vtuber-opacity-input');
      const reset = wrap.querySelector('.vtuber-opacity-reset');

      toggle.addEventListener('click', () => {
        const open = wrap.classList.toggle('open');
        toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      });

      input.addEventListener('input', () => {
        const pct = applyPageOpacity(input.value);
        try { window.localStorage.setItem(OPACITY_KEY, String(pct)); } catch (e) { /* ignore */ }
      });

      reset.addEventListener('click', () => {
        const pct = applyPageOpacity(OPACITY_DEFAULT);
        try { window.localStorage.setItem(OPACITY_KEY, String(pct)); } catch (e) { /* ignore */ }
      });

      document.body.appendChild(wrap);
      applyPageOpacity(saved);
    }

    wrap.classList.toggle('has-admin', Boolean(document.querySelector('.vtuber-admin-entry')));

    if (!opacityEventsReady) {
      opacityEventsReady = true;
      const closeOpacity = () => {
        const el = document.querySelector('.vtuber-opacity.open');
        if (!el) return;
        el.classList.remove('open');
        const btn = el.querySelector('.vtuber-opacity-toggle');
        if (btn) btn.setAttribute('aria-expanded', 'false');
      };

      document.addEventListener('click', (event) => {
        const el = document.querySelector('.vtuber-opacity.open');
        if (!el) return;
        if (event.target instanceof Node && !el.contains(event.target)) {
          closeOpacity();
        }
      });

      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeOpacity();
      });
    }
  }

  let progressBound = false;

  function updateProgress() {
    const bar = document.getElementById('ryuri-progress');
    if (!bar) return;
    const doc = document.documentElement;
    const max = Math.max(1, doc.scrollHeight - window.innerHeight);
    const ratio = Math.min(1, Math.max(0, window.scrollY / max));
    bar.style.transform = `scaleX(${ratio.toFixed(4)})`;
  }

  function setupReadingProgress() {
    const existing = document.getElementById('ryuri-progress');
    const isPost = Boolean(document.querySelector('#post #article-container'));
    if (!isPost) {
      if (existing) existing.remove();
      return;
    }
    if (!existing) {
      const bar = document.createElement('div');
      bar.id = 'ryuri-progress';
      bar.setAttribute('aria-hidden', 'true');
      document.body.appendChild(bar);
    }
    updateProgress();
    if (!progressBound) {
      progressBound = true;
      let ticking = false;
      const onScroll = () => {
        if (ticking) return;
        ticking = true;
        requestAnimationFrame(() => {
          ticking = false;
          updateProgress();
        });
      };
      window.addEventListener('scroll', onScroll, { passive: true });
      window.addEventListener('resize', onScroll, { passive: true });
    }
  }

  let profileMenusReady = false;

  function setupProfileMenus() {
    if (profileMenusReady) return;
    profileMenusReady = true;

    const hover = window.matchMedia('(hover: hover)');
    const closeAll = (except) => {
      document.querySelectorAll('.profile-link-wrap.open').forEach((wrap) => {
        if (wrap === except) return;
        wrap.classList.remove('open');
        const main = wrap.querySelector('.profile-link-main');
        if (main) main.setAttribute('aria-expanded', 'false');
      });
    };

    document.addEventListener('click', (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;
      if (target.closest('.profile-submenu')) return;
      const main = target.closest('.profile-link-main');
      if (main && !hover.matches) {
        const wrap = main.parentElement;
        if (!wrap.classList.contains('open')) {
          event.preventDefault();
          closeAll(wrap);
          wrap.classList.add('open');
          main.setAttribute('aria-expanded', 'true');
        }
        return;
      }
      closeAll(null);
    }, true);

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') closeAll(null);
    });
  }

  let shortcutsReady = false;

  function openSiteSearch() {
    const btn = document.querySelector('#search-button > .search');
    if (btn) btn.click();
  }

  function setupShortcutsAndButtons() {
    document.querySelectorAll('.error-search-btn').forEach((btn) => {
      if (btn.dataset.ryuriBound) return;
      btn.dataset.ryuriBound = '1';
      btn.addEventListener('click', openSiteSearch);
    });

    if (shortcutsReady) return;
    shortcutsReady = true;

    document.addEventListener('keydown', (event) => {
      const target = event.target instanceof Element ? event.target : null;
      const editing = target && (
        target.matches('input, textarea, select') ||
        target.hasAttribute('contenteditable')
      );
      const searchDialog = document.querySelector('#local-search .search-dialog');
      const searchOpen = searchDialog && getComputedStyle(searchDialog).display !== 'none';
      if (searchOpen) return;

      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        openSiteSearch();
        return;
      }
      if (!editing && !event.ctrlKey && !event.metaKey && !event.altKey && event.key === '/') {
        event.preventDefault();
        openSiteSearch();
      }
    });
  }

  function boot() {
    setupReveal();
    setupExternalLinks();
    setupAdminEntry();
    setupPageOpacity();
    setupReadingProgress();
    setupProfileMenus();
    setupShortcutsAndButtons();
  }

  ready(boot);
  document.addEventListener('pjax:complete', boot);

  console.log('%c RyuriHime ', 'background:#7c5aa6;color:#fff;font-weight:700;border-radius:6px;padding:3px 6px');
})();
