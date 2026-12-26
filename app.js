import { people, offices, site } from './site-data.js?v=20261120-1';

const backToTop = document.querySelector('.back-to-top');
if (backToTop) {
  const scrollPosition = () => Math.max(0, Math.min(window.scrollY, document.documentElement.scrollHeight - window.innerHeight));
  let previousScrollY = scrollPosition();
  let direction = 0;
  let distance = 0;
  let scheduled = false;
  let visible;
  const showBackToTop = next => {
    if (visible === next) return;
    visible = next;
    backToTop.classList.toggle('is-visible', next);
    backToTop.inert = !next;
    backToTop.setAttribute('aria-hidden', String(!next));
    backToTop.tabIndex = next ? 0 : -1;
  };
  const updateBackToTop = () => {
    scheduled = false;
    const y = scrollPosition();
    const delta = y - previousScrollY;
    previousScrollY = y;
    if (y < 300) {
      direction = 0;
      distance = 0;
      showBackToTop(false);
      return;
    }
    if (!delta) return;
    const nextDirection = Math.sign(delta);
    if (nextDirection !== direction) {
      direction = nextDirection;
      distance = 0;
    }
    distance += Math.abs(delta);
    // Hide promptly on an intentional upward scroll; ignore trackpad jitter.
    if (direction < 0 && distance >= 6) showBackToTop(false);
    else if (direction > 0 && distance >= 24) showBackToTop(true);
  };
  const resetBackToTop = () => {
    previousScrollY = scrollPosition();
    direction = 0;
    distance = 0;
    showBackToTop(previousScrollY >= 300);
  };
  window.addEventListener('scroll', () => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(updateBackToTop);
    }
  }, { passive: true });
  window.addEventListener('pageshow', resetBackToTop);
  resetBackToTop();
  // Keep the element rendered so CSS can finish (or reverse) the fade.
  backToTop.hidden = false;
}

const menu = document.querySelector('#mobile-navigation');
if (menu) {
  menu.addEventListener('click', event => { if (event.target.closest('a')) menu.open = false; });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.open) { menu.open = false; menu.querySelector('summary').focus(); }
  });
  document.addEventListener('click', event => { if (menu.open && !menu.contains(event.target)) menu.open = false; });
  matchMedia('(min-width: 1121px)').addEventListener('change', event => { if (event.matches) menu.open = false; });
}
const search = document.querySelector('#person-search');
const peopleCards = document.querySelector('#people-cards');
if (peopleCards) {
  const cards = [...peopleCards.querySelectorAll('.person-card')];
  const controls = document.querySelector('.people-controls');
  const previous = controls.querySelector('.people-previous');
  const next = controls.querySelector('.people-next');
  const range = document.querySelector('#people-range');
  const pageSize = () => 3;
  const remembered = Number.isInteger(history.state?.peopleStart) ? history.state.peopleStart : 0;
  let start = Math.floor(Math.max(0, Math.min(remembered, cards.length - 1)) / pageSize()) * pageSize();
  let controlsSeen = false;
  // Fetch the groups behind the arrows in advance, so their portraits are sharp at once.
  function loadNeighbours() {
    const size = pageSize();
    for (const card of cards.slice(Math.max(0, start - size), start + size * 3)) {
      card.querySelectorAll('img[loading="lazy"]').forEach(img => { img.loading = 'eager'; });
    }
  }
  function showPeople() {
    const size = pageSize();
    const end = Math.min(start + size, cards.length);
    cards.forEach((card, index) => { card.hidden = index < start || index >= end; });
    previous.disabled = start === 0;
    next.disabled = end === cards.length;
    if (controlsSeen) loadNeighbours();
    range.textContent = (size === 1 ? String(start + 1) : `${start + 1}–${end}`) + ` / ${cards.length}`;
    range.setAttribute('aria-label', `Näytetään asiantuntijat ${start + 1}–${end}, yhteensä ${cards.length}`);
    // Keep the current group when returning from an expert profile.
    history.replaceState({ ...history.state, peopleStart: start }, '');
  }
  function move(direction) {
    const size = pageSize();
    const lastPage = Math.floor((cards.length - 1) / size) * size;
    start = Math.max(0, Math.min(start + direction * size, lastPage));
    showPeople();
  }
  previous.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  controls.hidden = false;
  showPeople();
  // Only for a visitor who comes near the portraits, and after the page itself is ready.
  const whenPageReady = () => {
    if (!('IntersectionObserver' in window)) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      controlsSeen = true;
      loadNeighbours();
    }, { rootMargin: '600px 0px' });
    observer.observe(peopleCards);
  };
  if (document.readyState === 'complete') whenPageReady();
  else addEventListener('load', whenPageReady, { once: true });
}
if (search) {
  const cards = [...document.querySelectorAll('[data-person-name]')];
  const count = document.querySelector('#search-count');
  const clear = document.querySelector('#clear-search');
  const grids = [...document.querySelectorAll('.directory-grid')];
  const normalize = value => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('fi').trim().replace(/\s+/g, ' ');
  function filterPeople(updateURL = true) {
    const terms = normalize(search.value).split(' ').filter(Boolean);
    let total = 0;
    cards.forEach(card => {
      card.hidden = !terms.every(term => normalize(card.dataset.personName).includes(term));
      if (!card.hidden) total++;
    });
    grids.forEach(grid => {
      // Juristit and Sihteerit are separate grids; a heading goes with its grid.
      const empty = !grid.querySelector('.person-card:not([hidden])');
      grid.hidden = empty;
      const title = grid.previousElementSibling;
      if (title?.classList.contains('directory-group-title')) title.hidden = empty;
    });
    document.querySelector('#search-empty').hidden = total !== 0;
    count.textContent = total + (total === 1 ? ' henkilö' : ' henkilöä');
    clear.hidden = search.value.length === 0;
    if (updateURL) {
      const url = new URL(location.href);
      if (search.value.trim()) url.searchParams.set('q', search.value.trim());
      else url.searchParams.delete('q');
      history.replaceState(history.state, '', url);
    }
  }
  search.addEventListener('input', () => filterPeople());
  clear.addEventListener('click', () => { search.value = ''; filterPeople(); search.focus(); });
  function readSearch() { search.value = new URLSearchParams(location.search).get('q') || ''; filterPeople(false); }
  addEventListener('popstate', readSearch);
  addEventListener('pageshow', readSearch);
  search.disabled = false;
  readSearch();
}
const form = document.querySelector('#contact-form');
const serviceSearch = document.querySelector('#service-search');
if (serviceSearch) {
  const rows = [...document.querySelectorAll('.practice-row')];
  const count = document.querySelector('#service-count');
  const clear = document.querySelector('#clear-service-search');
  const normalize = text => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('fi');
  function filterServices() {
    const terms = normalize(serviceSearch.value).trim().split(/\s+/).filter(Boolean);
    let visible = 0;
    rows.forEach(row => {
      row.hidden = !terms.every(term => normalize(row.textContent).includes(term));
      if (!row.hidden) visible++;
    });
    count.textContent = visible + (visible === 1 ? ' palvelu' : ' palvelua');
    document.querySelector('#service-empty').hidden = visible !== 0;
    clear.hidden = serviceSearch.value.length === 0;
  }
  serviceSearch.addEventListener('input', filterServices);
  clear.addEventListener('click', () => { serviceSearch.value = ''; filterServices(); serviceSearch.focus(); });
  addEventListener('pageshow', filterServices);
  serviceSearch.disabled = false;
  filterServices();
}
if (form) {
  const byId = id => document.getElementById(id);
  const topicSelect = byId('topic'), officeSelect = byId('office');
  const formView = byId('form-view'), receipt = byId('receipt-view'), errorSummary = byId('form-error-summary');
  const requiredIds = ['topic', 'message', 'name', 'email'];
  const selectedOffice = () => offices.find(office => office.id === officeSelect.value);
  let draft = null;
  const draftFields = ['name', 'email', 'phone', 'message'];
  const rememberDraft = () => { draft = Object.fromEntries(draftFields.map(id => [id, byId(id).value])); };
  form.addEventListener('input', rememberDraft);
  function updateDirectContact() {
    const office = selectedOffice();
    // All enquiries go to the office, which answers fastest and routes them to the right expert.
    byId('quick-phone').href = 'tel:' + (office?.tel || offices[0].tel);
    byId('quick-email').href = 'mailto:' + site.email;
    byId('form-recipient').hidden = !office;
    byId('form-recipient').textContent = office ? 'Yhteydenotto: ' + office.name : '';
  }
  function writeSelection() {
    const url = new URL(location.href);
    // Only public routing identifiers enter the URL, never form contents.
    [['aihe', topicSelect.value], ['toimipaikka', officeSelect.value === 'any' ? '' : officeSelect.value]].forEach(([key, value]) => {
      if (value) url.searchParams.set(key, value); else url.searchParams.delete(key);
    });
    history.replaceState({ ...history.state, contactPreview: false }, '', url);
  }
  function readSelection() {
    const params = new URLSearchParams(location.search);
    // Older links may still carry ?henkilo=; it only pre-fills the topic, the message still goes to the office.
    const person = people.find(person => person.id === params.get('henkilo'));
    const topic = params.get('aihe') || person?.topic || '';
    topicSelect.value = [...topicSelect.options].some(option => option.value === topic) ? topic : '';
    officeSelect.value = offices.some(office => office.id === params.get('toimipaikka')) ? params.get('toimipaikka') : 'any';
    updateDirectContact();
  }
  officeSelect.addEventListener('change', () => { updateDirectContact(); writeSelection(); });
  topicSelect.addEventListener('change', writeSelection);
  function validateField(id) {
    const input = byId(id);
    let message = '';
    if (!input.value.trim()) message = { name: 'Kirjoita nimesi.', email: 'Kirjoita sähköpostiosoitteesi.', topic: 'Valitse aihe tai ”Muu asia / en ole varma”.', message: 'Kirjoita lyhyt kuvaus asiasta.' }[id];
    else if (id === 'email' && !input.validity.valid) message = 'Tarkista sähköpostiosoite, esimerkiksi nimi@esimerkki.fi.';
    byId(id + '-error').textContent = message;
    if (message) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
    return !message;
  }
  requiredIds.forEach(id => {
    const input = byId(id);
    function revalidate() {
      if (input.hasAttribute('aria-invalid')) {
        validateField(id);
        if (!requiredIds.some(field => byId(field).getAttribute('aria-invalid') === 'true')) errorSummary.hidden = true;
      }
    }
    input.addEventListener('input', revalidate); input.addEventListener('change', revalidate);
  });
  function showForm(focus = false) {
    formView.hidden = false; receipt.hidden = true;
    // Some browsers restore form controls after popstate. Restore the in-memory draft after that step.
    requestAnimationFrame(() => {
      if (draft) draftFields.forEach(id => { byId(id).value = draft[id]; });
      if (focus) byId('name').focus({ preventScroll: true });
    });
  }
  function showReceipt(focus = false) {
    byId('receipt-topic').textContent = topicSelect.selectedOptions[0]?.textContent || 'Ei valintaa';
    byId('receipt-office').textContent = selectedOffice()?.name || 'Ei toivetta';
    for (const id of ['name', 'email', 'message']) byId('receipt-' + id).textContent = byId(id).value.trim();
    formView.hidden = true; receipt.hidden = false;
    if (focus) byId('receipt-title').focus();
  }
  // Attach prevention before enabling the form. Without data-send-to nothing is sent or stored.
  form.addEventListener('submit', event => {
    event.preventDefault();
    const invalid = requiredIds.filter(id => !validateField(id));
    errorSummary.hidden = invalid.length === 0;
    if (invalid.length) {
      errorSummary.textContent = 'Tarkista ' + invalid.length + (invalid.length === 1 ? ' merkitty kenttä.' : ' merkittyä kenttää.');
      byId(invalid[0]).focus(); return;
    }
    rememberDraft();
    if (form.dataset.sendTo) { sendMessage(); return; }
    history.pushState({ ...history.state, contactPreview: true }, '', location.href);
    showReceipt(true);
  });
  // The content management version marks the form when it really sends.
  async function sendMessage() {
    const button = form.querySelector('button[type="submit"]');
    if (button.disabled) return;
    button.disabled = true;
    const body = new FormData();
    for (const id of ['topic', 'message', 'name', 'email', 'phone', 'office', 'website']) body.append(id, byId(id).value);
    let sent = false;
    try {
      const response = await fetch(form.dataset.sendTo, { method: 'POST', body, headers: { 'X-CSRFToken': form.dataset.csrf }, credentials: 'same-origin' });
      sent = response.ok && (await response.json()).ok;
    } catch { /* The message below tells what to do. */ }
    button.disabled = false;
    if (!sent) {
      errorSummary.textContent = 'Viestin lähetys ei onnistunut. Soita meille tai lähetä sähköpostia osoitteeseen ' + site.email + '.';
      errorSummary.hidden = false;
      return;
    }
    showReceipt();
    byId('receipt-title').textContent = 'Kiitos, viestisi on lähetetty.';
    byId('receipt-title').nextElementSibling.textContent = 'Toimistomme ottaa sinuun yhteyttä. Alla näet lähettämäsi tiedot.';
    byId('back-to-form').hidden = true;
    byId('receipt-title').focus();
    draft = null;
    form.reset();
  }
  byId('back-to-form').addEventListener('click', () => {
    if (history.state?.contactPreview) history.back(); else showForm(true);
  });
  addEventListener('popstate', () => { readSelection(); if (history.state?.contactPreview) showReceipt(true); else showForm(); });
  addEventListener('pageshow', () => {
    readSelection();
    if (history.state?.contactPreview && requiredIds.every(id => byId(id).value.trim())) showReceipt(); else showForm();
  });
  readSelection();
  byId('contact-fields').disabled = false;
}

// The next page is fetched while the visitor is still pressing its link, so it opens at once.
if (!navigator.connection?.saveData) {
  const fetched = new Set([location.pathname]);
  const fetchPage = event => {
    const link = event.target.closest?.('a[href]');
    if (!link || link.origin !== location.origin || link.target || link.hasAttribute('download')) return;
    if (!/^\/(admin|account)\//.test(link.pathname) && /(\/|\.html)$/.test(link.pathname) && !fetched.has(link.pathname)) {
      fetched.add(link.pathname);
      const hint = document.createElement('link');
      hint.rel = 'prefetch';
      hint.href = link.pathname + link.search;
      document.head.append(hint);
    }
  };
  document.addEventListener('pointerover', fetchPage, { passive: true });
  document.addEventListener('focusin', fetchPage);
}
