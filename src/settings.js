// Display settings, on every page: text size, spacing, theme and movement, in casebook-core's words. They are kept in this browser only.
// Casebook, on the same site, keeps its reader settings under this key, so a choice made in either applies to both.
(() => {
/*__SLIDES__*/
  addEventListener('DOMContentLoaded', () => document.querySelectorAll('.slides').forEach(slides));
  const KEY = 'casebook:settings', root = document.documentElement;
  const OPTIONS = {
    textSize: ['Text size', [['standard', 'Standard'], ['large', 'Large'], ['larger', 'Larger']]],
    spacing: ['Spacing', [['standard', 'Standard'], ['wide', 'Wide']]],
    theme: ['Theme', [['device', 'As this device'], ['light', 'Light'], ['dark', 'Dark']]],
    motion: ['Movement', [['device', 'As this device'], ['reduce', 'Less']]],
  };
  const saved = () => { try { const s = JSON.parse(localStorage.getItem(KEY)); return s && typeof s === 'object' && !Array.isArray(s) ? s : {}; } catch { return {}; } };
  const known = s => Object.fromEntries(Object.entries(OPTIONS).map(([k, [, vals]]) => [k, vals.some(([v]) => v === s[k]) ? s[k] : vals[0][0]]));
  let now = known(saved());
  function apply() {
    root.dataset.text = now.textSize; root.dataset.spacing = now.spacing; root.dataset.motion = now.motion;
    if (now.theme === 'device') delete root.dataset.theme; else root.dataset.theme = now.theme;
    // the browser's toolbar follows the page
    const metas = [...document.querySelectorAll('meta[name="theme-color"]')];
    metas.forEach(m => { m.dataset.own ||= m.content; });
    metas.forEach(m => { m.content = now.theme === 'device' ? m.dataset.own : metas[now.theme === 'dark' ? 1 : 0].dataset.own; });
  }
  apply();  // before the page is drawn, so it never flashes the wrong colours
  let dialog;
  const sync = () => dialog?.querySelectorAll('input').forEach(i => { i.checked = now[i.name.slice(4)] === i.value; });
  function open() {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.className = 'dialog dialog--centre settings no-print'; dialog.setAttribute('aria-labelledby', 'setTitle');
      dialog.innerHTML = `<div class="dialog__head"><h2 id="setTitle">Display settings</h2><button type="button" class="icon-button" aria-label="Close"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg></button></div>
        <div class="dialog__body" tabindex="0">${Object.entries(OPTIONS).map(([k, [legend, vals]]) =>
        `<fieldset class="field"><legend>${legend}</legend><div class="segmented">${vals.map(([v, l]) => `<label><input type="radio" name="set-${k}" value="${v}"><span data-words="${l}">${l}</span></label>`).join('')}</div></fieldset>`).join('')}
        <p class="small muted">Kept in this browser, and shared with Casebook if you use it here. Printed scopes always use the standard size and light colours.</p></div>`;
      dialog.addEventListener('change', e => {
        now = { ...now, [e.target.name.slice(4)]: e.target.value };
        try { localStorage.setItem(KEY, JSON.stringify({ ...saved(), ...now })); } catch { /* not remembered */ }
        apply();
      });
      dialog.addEventListener('click', e => { if (e.target === dialog || e.target.closest('.icon-button')) dialog.close(); });
      document.body.append(dialog);
    }
    sync(); dialog.showModal();
    dialog.querySelectorAll('.segmented').forEach(slides);  // once it can be measured
  }
  addEventListener('storage', e => { if (e.key === KEY || e.key === null) { now = known(saved()); apply(); sync(); } });
  document.addEventListener('click', e => {
    if (!e.target.closest?.('[data-settings]')) return;
    const menu = document.getElementById('more'); if (menu?.contains(e.target)) menu.firstElementChild.focus();  // where focus goes back to: the item itself is about to hide
    if (menu) menu.open = false;
    open();
  });
})();
