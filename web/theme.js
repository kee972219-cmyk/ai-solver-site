/* 主题（浅色 / 深色）：在样式生效前写入 data-theme，避免首屏闪色；
   切换时用 View Transitions 的 clip-path 圆形动画，从触点向外扩散铺满页面。 */
(function () {
  'use strict';

  const KEY = 'tipoplan.theme.v1';
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function stored() {
    try {
      const v = window.localStorage.getItem(KEY);
      return v === 'light' || v === 'dark' ? v : '';
    } catch (_) {
      return '';
    }
  }

  function system() {
    return media && media.matches ? 'dark' : 'light';
  }

  function resolve() {
    return stored() || system();
  }

  function paint(theme) {
    const dark = theme === 'dark';
    root.setAttribute('data-theme', dark ? 'dark' : 'light');
    root.style.colorScheme = dark ? 'dark' : 'light';
    const meta = document.getElementById('themeColor');
    if (meta) meta.setAttribute('content', dark ? '#202124' : '#ffffff');
    const btn = document.getElementById('themeBtn');
    if (btn) {
      const label = dark ? '切换到浅色模式' : '切换到深色模式';
      btn.setAttribute('aria-pressed', dark ? 'true' : 'false');
      btn.setAttribute('aria-label', label);
      btn.setAttribute('title', label);
    }
  }

  function prefersReduced() {
    return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function setCircle(x, y) {
    const w = window.innerWidth || root.clientWidth || 0;
    const h = window.innerHeight || root.clientHeight || 0;
    const r = Math.max(
      Math.hypot(x, y),
      Math.hypot(w - x, y),
      Math.hypot(x, h - y),
      Math.hypot(w - x, h - y)
    );
    root.style.setProperty('--theme-x', x.toFixed(1) + 'px');
    root.style.setProperty('--theme-y', y.toFixed(1) + 'px');
    root.style.setProperty('--theme-r', Math.ceil(r) + 'px');
  }

  function clearCircle() {
    root.style.removeProperty('--theme-x');
    root.style.removeProperty('--theme-y');
    root.style.removeProperty('--theme-r');
  }

  function toggle(origin) {
    const next = resolve() === 'dark' ? 'light' : 'dark';
    try {
      window.localStorage.setItem(KEY, next);
    } catch (_) {
      /* 隐私模式等场景写不进去也不影响本次切换 */
    }
    const x = origin && typeof origin.x === 'number' ? origin.x : (window.innerWidth || 0) / 2;
    const y = origin && typeof origin.y === 'number' ? origin.y : 0;
    if (prefersReduced() || typeof document.startViewTransition !== 'function') {
      paint(next);
      return next;
    }
    setCircle(x, y);
    let cleaned = false;
    const cleanup = () => {
      if (cleaned) return;
      cleaned = true;
      clearCircle();
    };
    const transition = document.startViewTransition(() => paint(next));
    if (transition.finished && transition.finished.then) {
      transition.finished.then(cleanup, cleanup);
    } else {
      cleanup();
    }
    return next;
  }

  if (media) {
    const onChange = () => {
      if (!stored()) paint(resolve());
    };
    if (media.addEventListener) media.addEventListener('change', onChange);
    else if (media.addListener) media.addListener(onChange);
  }

  paint(resolve());

  window.TipoTheme = {
    KEY: KEY,
    resolve: resolve,
    current: () => (root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'),
    apply: paint,
    toggle: toggle,
    refresh: () => paint(resolve()),
  };
})();
