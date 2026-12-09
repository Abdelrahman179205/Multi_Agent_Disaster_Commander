'use strict';
// Presentation-only. No network requests and no access to simulation state.
(() => {
  const button = document.getElementById('present');
  const caption = button.querySelector('span');
  function sync() {
    const active = !!document.fullscreenElement;
    button.setAttribute('aria-pressed', String(active));
    caption.textContent = active ? 'Exit fullscreen' : 'Present';
    button.title = active ? 'Exit fullscreen (Esc)' : 'Enter fullscreen presentation';
  }
  if (!document.fullscreenEnabled) { button.hidden = true; return; }
  button.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (error) {
      console.warn('Fullscreen is unavailable:', error);
    }
    sync();
  });
  document.addEventListener('fullscreenchange', sync);
  sync();
})();
