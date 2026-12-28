// Display settings, on every page: text size, line spacing and colours. They are kept in this browser only.
// Casebook, on the same site, keeps its reader settings under this key, so a choice made in either applies to both.
(() => {
  const KEY = 'casebook:settings', root = document.documentElement;
  const OPTIONS = {
    textSize: ['Text size', [['standard', 'Standard'], ['large', 'Large'], ['larger', 'Larger']]],
    spacing: ['Line spacing', [['standard', 'Standard'], ['wide', 'Wide']]],
    theme: ['Colours', [['device', 'Same as device'], ['light', 'Light'], ['dark', 'Dark']]],
  };
  const saved = () => { try { const s = JSON.parse(localStorage.getItem(KEY)); return s && typeof s === 'object' && !Array.isArray(s) ? s : {}; } catch { return {}; } };
  const known = s => Object.fromEntries(Object.entries(OPTIONS).map(([k, [, vals]]) => [k, vals.some(([v]) => v === s[k]) ? s[k] : vals[0][0]]));
  let now = known(saved());
  function apply() {
    root.dataset.text = now.textSize; root.dataset.spacing = now.spacing;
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
      dialog.className = 'settings no-print'; dialog.setAttribute('aria-labelledby', 'setTitle');
      dialog.innerHTML = `<h2 id="setTitle">Display settings</h2>${Object.entries(OPTIONS).map(([k, [legend, vals]]) =>
        `<fieldset><legend>${legend}</legend>${vals.map(([v, l]) => `<label><input type="radio" name="set-${k}" value="${v}">${l}</label>`).join('')}</fieldset>`).join('')}
        <p class="small muted">Kept in this browser, and shared with Casebook if you use it here. Printed scopes always use the standard size and light colours.</p>
        <button type="button" class="btn primary">Done</button>`;
      dialog.addEventListener('change', e => {
        now = { ...now, [e.target.name.slice(4)]: e.target.value };
        try { localStorage.setItem(KEY, JSON.stringify({ ...saved(), ...now })); } catch { /* not remembered */ }
        apply();
      });
      dialog.addEventListener('click', e => { if (e.target === dialog || e.target.closest('.btn')) dialog.close(); });
      document.body.append(dialog);
    }
    sync(); dialog.showModal();
  }
  addEventListener('storage', e => { if (e.key === KEY || e.key === null) { now = known(saved()); apply(); sync(); } });
  document.addEventListener('click', e => {
    if (!e.target.closest?.('[data-settings]')) return;
    const menu = document.getElementById('more'); if (menu) menu.open = false;
    open();
  });
})();
