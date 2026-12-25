// Blurry preview first, then the sharp picture. kuvat.css shows the preview (--sumu) in
// every img[data-sumu] and keeps the half-loaded picture out of sight. Once the picture is
// decoded, the attribute is removed and the image is styled exactly as it was without this file.
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const capture = new URLSearchParams(location.search).has('design-capture');
const supported = matchMedia('(scripting: enabled)').matches && 'IntersectionObserver' in window;
const seen = new Map(); // image → when its preview came on screen
const covers = new Map(); // image → layer on top of it: the loading mark, then the fading preview
const previews = new WeakMap(); // image → its preview as an image element
let ready = [];
let nextChange = 0;

// Measured from the screen, because the containing block differs between pages and browsers.
// Everything is read before anything is written, so many cards cost one layout.
const placeCovers = list => {
  const boxes = list.map(img => [covers.get(img), img.getBoundingClientRect(), covers.get(img).getBoundingClientRect()]);
  for (const [{ style }, box, now] of boxes) {
    style.left = `${(parseFloat(style.left) || 0) + box.left - now.left}px`;
    style.top = `${(parseFloat(style.top) || 0) + box.top - now.top}px`;
    style.width = `${box.width}px`;
    style.height = `${box.height}px`;
  }
};
const addCovers = list => {
  for (const img of list) {
    if (covers.has(img)) continue;
    const cover = document.createElement('span');
    cover.className = 'sumu-peite';
    cover.setAttribute('aria-hidden', 'true');
    covers.set(img, cover);
    img.after(cover);
  }
  placeCovers(list);
};
const removeCover = img => {
  covers.get(img)?.remove();
  covers.delete(img);
};

// The loading mark appears only when an image has been on screen for a second and is not ready.
const resizer = supported && new ResizeObserver(() => placeCovers([...covers.keys()].filter(img => seen.has(img))));
const observer = supported && new IntersectionObserver(entries => {
  const now = performance.now();
  for (const { target, isIntersecting } of entries) {
    if (isIntersecting) seen.set(target, now);
    else stopWaiting(target);
  }
  setTimeout(() => {
    const slow = entries.map(entry => entry.target).filter(img => !img.complete && seen.get(img) === now);
    if (!slow.length) return;
    addCovers(slow);
    slow.forEach(img => covers.get(img).classList.add('sumu-lataa'));
    resizer.observe(document.body);
  }, 1000);
});
const stopWaiting = img => {
  seen.delete(img);
  removeCover(img);
};

// The preview moves onto the cover and fades out there: only opacity is animated.
const lookOf = img => {
  const look = getComputedStyle(img);
  const style = `all:initial;position:absolute;inset:0;width:100%;height:100%;overflow:hidden;object-fit:${look.objectFit};`
    + `object-position:${look.backgroundPosition};filter:${look.filter};mix-blend-mode:${look.mixBlendMode}`;
  // Around a cut-out the picture fades in too, unless it draws a surface or a shadow of its own.
  const plain = look.boxShadow === 'none' && look.backgroundColor === 'rgba(0, 0, 0, 0)';
  if (look.mixBlendMode === 'normal') return { img, style, plain, zIndex: look.zIndex };
  // A portrait multiplied with its frame needs the surface of the frame under the preview.
  const box = img.getBoundingClientRect();
  const { left, top, width, height } = img.parentElement.getBoundingClientRect();
  const { backgroundColor, backgroundImage } = getComputedStyle(img.parentElement);
  return { img, style, surface: {
    backgroundColor, backgroundImage, backgroundSize: `${width}px ${height}px`,
    backgroundPosition: `${left - box.left}px ${top - box.top}px`
  } };
};
const fade = ({ img, style, plain, zIndex = 'auto', surface }) => {
  const cover = covers.get(img);
  const preview = previews.get(img);
  preview.style.cssText = style;
  Object.assign(cover.style, { zIndex }, surface);
  cover.append(preview);
  // Not from zero, which would delay the moment when the browser counts the picture as shown.
  if (plain) img.animate({ opacity: [.01, 1] }, { duration: 200, easing: 'ease-out' });
  cover.animate({ opacity: [1, 0] }, { duration: 450, easing: 'ease-in-out', fill: 'forwards' })
    .onfinish = () => removeCover(img);
};
const showReady = () => {
  const now = performance.now();
  const list = ready;
  ready = [];
  nextChange = now + 100;
  // Off-screen images and ones that came at once, usually from the cache, change without an effect.
  const fading = reduced.matches ? [] : list.filter(img => now - seen.get(img) > 120);
  addCovers(fading);
  fading.map(lookOf).forEach(fade);
  for (const img of list) {
    observer.unobserve(img);
    seen.delete(img);
    img.removeAttribute('data-sumu');
    if (!fading.includes(img)) removeCover(img);
  }
};
const whenLoaded = async ({ target }) => {
  const preview = new Image();
  preview.src = target.style.getPropertyValue('--sumu').replace(/^\s*url\(["']?|["']?\)\s*$/g, '');
  previews.set(target, preview);
  // Decoding first keeps the change smooth, but no image waits for it longer than a second.
  await Promise.race([
    Promise.allSettled([target.decode(), preview.decode()]),
    new Promise(done => setTimeout(done, 1000))
  ]);
  ready.push(target);
  // The first image changes at once, those that follow closely change together.
  if (ready.length === 1) setTimeout(requestAnimationFrame, nextChange - performance.now(), showReady);
};
const whenFailed = img => {
  observer.unobserve(img);
  stopWaiting(img);
  // The preview stays, unless there is an alternative text to read in its place.
  if (img.alt) img.removeAttribute('data-sumu');
};

for (const img of document.querySelectorAll('img[data-sumu]')) {
  if (capture || !supported || (img.complete && img.naturalWidth)) {
    img.removeAttribute('data-sumu');
    continue;
  }
  img.dataset.sumu = 'lataa';
  img.addEventListener('load', whenLoaded, { once: true });
  img.addEventListener('error', () => whenFailed(img));
  if (img.complete) whenFailed(img);
  else observer.observe(img);
}
