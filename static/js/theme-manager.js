(function () {
  const mediaQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function applyTheme(mode) {
    const resolvedMode = (mode === 'light' || mode === 'dark' || mode === 'system') ? mode : 'system';
    const isDark = resolvedMode === 'dark' || (resolvedMode === 'system' && Boolean(mediaQuery && mediaQuery.matches));
    document.documentElement.classList.toggle('dark', isDark);
    document.documentElement.dataset.themeMode = resolvedMode;
    window.dispatchEvent(new CustomEvent('portal-theme-changed', {
      detail: { mode: resolvedMode, isDark }
    }));
    return isDark;
  }

  window.PortalTheme = {
    getMode() {
      return localStorage.getItem('theme') || 'system';
    },
    isDark() {
      return document.documentElement.classList.contains('dark');
    },
    set(mode) {
      localStorage.setItem('theme', mode);
      return applyTheme(mode);
    },
    cycle() {
      const order = ['light', 'dark', 'system'];
      const next = order[(order.indexOf(this.getMode()) + 1) % order.length];
      return this.set(next);
    },
    toggle() {
      return this.set(this.isDark() ? 'light' : 'dark');
    }
  };

  window.togglePortalTheme = function () {
    return window.PortalTheme.toggle();
  };

  if (mediaQuery && mediaQuery.addEventListener) {
    mediaQuery.addEventListener('change', function () {
      if (window.PortalTheme.getMode() === 'system') {
        applyTheme('system');
      }
    });
  }
})();
