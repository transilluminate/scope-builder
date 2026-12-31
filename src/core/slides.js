/* casebook-core v0.2.5, copied by tools/update_core.mjs. Don't edit it here. */
/**
 * Slides a row's marker from the last thing that was on to the next. styles/slides.css puts the marker in its place, with no
 * script; this only plays the way there. The move is a `translate`, which a browser keeps up while the page is busy.
 */
const ON = 'input:checked + span, [aria-pressed="true"], [aria-current]';

const rows = new WeakMap();

const spotOf = (row, on) => {
  const [r, o] = [row.getBoundingClientRect(), on.getBoundingClientRect()];
  return { x: o.left - r.left, y: o.top - r.top, width: o.width };
};
/** A time in CSS, in ms: a build may write 240ms as .24s. */
const ms = (time) => parseFloat(time) * (/\dms\s*$/.test(time) ? 1 : 1000) || 0;

/** Plays the way to what is on now, if that has changed. */
function slide(row) {
  const was = rows.get(row);
  const on = row.querySelector(ON);
  if (!was || on === was.on) return;
  const marker = getComputedStyle(row, '::before');
  const spot = on && spotOf(row, on);
  let from = was.on?.isConnected ? spotOf(row, was.on) : was.spot;
  // Still on its way: on from where it has got to.
  if (from && was.playing.some((a) => a.playState === 'running')) {
    const [x = 0, y = 0] = marker.translate.split(' ').map((n) => parseFloat(n) || 0);
    from = { x: from.x + x, y: from.y + y, width: parseFloat(marker.width) };
  }
  was.playing.forEach((a) => a.cancel());
  rows.set(row, { on, spot, playing: [] });
  const duration = ms(marker.getPropertyValue('--duration-slide'));
  if (!spot || !from || !duration || marker.content === 'none') return;
  const how = { duration, easing: marker.getPropertyValue('--ease').trim() || 'ease-out', pseudoElement: '::before' };
  // Two animations, since a width can't be handed over as a move can, and one of both would hold the move back.
  const playing = [row.animate({ translate: [`${from.x - spot.x}px ${from.y - spot.y}px`, '0px 0px'] }, how)];
  if (Math.abs(from.width - spot.width) > 0.5) playing.push(row.animate({ width: [`${from.width}px`, `${spot.width}px`] }, how));
  rows.set(row, { on, spot, playing });
}

/** For a row's `ref`: `<div class="slides" ref={slides}>`. */
function slides(row) {
  if (!row || rows.has(row)) return;
  const on = row.querySelector(ON);
  rows.set(row, { on, spot: on && spotOf(row, on), playing: [] });
  new MutationObserver(() => slide(row)).observe(row, {
    subtree: true,
    childList: true,
    attributeFilter: ['aria-pressed', 'aria-current'],
  });
  row.addEventListener('change', () => slide(row));
}
