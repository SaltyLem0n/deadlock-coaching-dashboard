'use strict';

const root = document.documentElement;
root.classList.replace('no-js', 'js');

function redirectOldBookmark() {
  if (document.body.dataset.page !== 'home') return;
  const hash = location.hash;
  const destinations = {
    '#features': 'features.html',
    '#results': 'results.html',
    '#guide': 'guide.html',
    '#about': 'about.html',
    '#attribution': 'about.html#attribution',
    '#references': 'about.html#references',
  };
  const destination = /^#ref-\d+$/.test(hash) ? 'about.html' + hash : destinations[hash];
  if (destination) location.replace(destination);
}
redirectOldBookmark();
window.addEventListener('hashchange', redirectOldBookmark);

const menuButton = document.querySelector('.menu-toggle');
const sidebar = document.querySelector('#mw-panel');
const header = document.querySelector('.site-header');
if (menuButton) menuButton.hidden = false;

function setMenu(open) {
  if (!menuButton) return;
  menuButton.setAttribute('aria-expanded', String(open));
  document.body.classList.toggle('menu-open', open);
}

if (menuButton && sidebar) {
  menuButton.addEventListener('click', () => setMenu(menuButton.getAttribute('aria-expanded') !== 'true'));
  sidebar.addEventListener('click', (event) => {
    if (event.target.closest('a')) setMenu(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menuButton.getAttribute('aria-expanded') === 'true') {
      setMenu(false);
      menuButton.focus();
    }
  });
  document.addEventListener('click', (event) => {
    if (!sidebar.contains(event.target) && !menuButton.contains(event.target)) setMenu(false);
  });
  window.matchMedia('(max-width: 800px)').addEventListener('change', () => setMenu(false));
}

function updateHeaderHeight() {
  if (!header) return;
  root.style.setProperty('--header-height', header.getBoundingClientRect().height + 'px');
}
window.addEventListener('resize', updateHeaderHeight);
if ('ResizeObserver' in window && header) new ResizeObserver(updateHeaderHeight).observe(header);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(updateHeaderHeight);
updateHeaderHeight();

function preference(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch {
    // Controls remain functional for the current view when storage is disabled.
  }
}

const width = document.querySelector('#pt-fixedwidth-toggle a');
const defaultWidth = root.style.getPropertyValue('--fixed-width');

function applyWidth(expanded) {
  if (!width) return;
  root.style.setProperty('--fixed-width', expanded ? '100%' : defaultWidth);
  width.className = expanded ? 'is-fullscreen' : 'is-fixed';
  width.textContent = expanded ? 'Fixed width' : 'Full width';
  width.setAttribute('aria-label', expanded ? 'Switch to fixed-width layout' : 'Switch to full-width layout');
  width.setAttribute('aria-pressed', String(expanded));
}

if (width) {
  applyWidth(preference('deadlock-width') === 'full');
  width.addEventListener('click', (event) => {
    event.preventDefault();
    const expanded = width.classList.contains('is-fixed');
    applyWidth(expanded);
    preference('deadlock-width', expanded ? 'full' : 'fixed');
  });
  width.addEventListener('keydown', (event) => {
    if (event.key === ' ') {
      event.preventDefault();
      width.click();
    }
  });
}

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
let cityFrame = 0;
function panCity() {
  cityFrame = 0;
  if (reducedMotion.matches) return;
  const travel = document.documentElement.scrollHeight - window.innerHeight;
  const progress = travel > 0 ? Math.max(0, Math.min(window.scrollY / travel, 1)) : 0;
  document.body.style.setProperty('--city-x', (-2 + progress * 5).toFixed(2) + 'vw');
  document.body.style.setProperty('--city-y', (4 - progress * 11).toFixed(2) + 'vh');
}
function scheduleCityPan() {
  if (!cityFrame && !reducedMotion.matches) cityFrame = requestAnimationFrame(panCity);
}
window.addEventListener('scroll', scheduleCityPan, { passive: true });
window.addEventListener('resize', scheduleCityPan);
window.addEventListener('pageshow', scheduleCityPan);
reducedMotion.addEventListener('change', scheduleCityPan);
const mainEl = document.querySelector('main');
if ('ResizeObserver' in window && mainEl) new ResizeObserver(scheduleCityPan).observe(mainEl);
panCity();

const studies = {
  'live-v2': [
    'Continuous Live-v2 (live-v2-20261119-ranked500): Honest negative held-out comparison',
    'On 100 held-out ranked matches (91,984 five-second frames), the 80-feature calibrated Logistic Regression model scored 0.200224 match-balanced Brier (95% CI [0.170870, 0.231120]), worse than the 1-feature soul-lead logistic baseline\'s 0.173285 (95% CI [0.1574, 0.1912]; paired difference +0.026939, 95% CI [+0.002772, +0.054120]). Sigmoid calibration worsened raw Brier (0.182462 → 0.200224), and removing inventory/unspent features slightly improved Brier (0.199796). The model stays explicitly marked experimental (production_approved: false) with an amber warning in the local UI.'
  ],
  'comeback-12m': [
    'ICT 336 12:00 Comeback Model (comeback_pipeline.joblib): Released trailing-team recovery classifier',
    'Unlike fixed-side match-winner prediction, this Logistic Regression pipeline (C = 10.0) scores whichever team trails on souls at 12:00 using 12-minute soul deficit and 9:00→12:00 deficit change. Across 400 development matches (five 40-match validation folds), it achieved 0.1935 validation Brier (vs. 0.2169 dummy). Evaluated once on 100 reserved final-test matches (42 comebacks, 58 losses), it achieved 0.2165 Brier vs. 0.2508 dummy — a 13.67% relative Brier reduction meeting the predeclared 10% criterion (ROC-AUC 0.7196 vs. 0.5000).'
  ],
  'browser-bulk': [
    'Multi-Date Browser-Bulk Candidate (browser-bulk-v1-balanced8000): Late-game objective gains, offline-only',
    'Fitted on 8,000 development games across 4 UTC dates (created_at-purged 3,626 fit / 981 tune / 1,319 calibrate) and evaluated once on 1,200 availability-amended final games across 8 UTC start dates (10,314 coarse snapshots; Part 130 pre-scoring replacement disclosed). The additive (+Death +Objectives) pipeline achieved 0.182127 match-balanced Brier vs. 0.187988 soul-lead logistic (paired Δ −0.005861, match 95% CI [−0.008108, −0.003585]), with reductions concentrated in 30+m (0.089191 vs. 0.102726) and 40+m (0.113400 vs. 0.137323) observations using historical objective features. At post hoc exact 9/15/20m cutoffs (1,180 common games), all three paired 95% CIs span zero. Not activated live because historical objectives include Shrine and Patron states unavailable in the verified live objective SSE contract.'
  ],
  'ldo-v1': [
    'LDO-v1 (ldo-v1): Exploratory 5-step death & objective ladder with Codex review caveats',
    'Evaluated on 202 designated final matches (190,332 frames from a single 52-minute window on 19 Nov 2026) after fitting on 612 / 102 / 102 matches. Overall (0–40+m), Step 4 Additive (0.19222) and Step 5 Products (0.19265) did not beat soul-lead logistic (0.19157). While 30+m (0.10182 vs. 0.11277, n = 166) and 40+m (0.09545 vs. 0.13263, n = 61) point estimates favored Step 4, independent Codex review confirmed that all paired 95% match-bootstrap intervals include zero, development fit/tune/calibrate boundaries lacked outcome-availability purging, final metadata predated protocol freeze, and 30+m death/objective strata are heavily confounded by economy.'
  ],
  'ict324': [
    'ICT 324 Fixed-Cutoff Checkpoints (9:00, 15:00, 20:00): Provenance & expanded main study',
    'The local ICT 336 desk preserves the frozen 639-fit ICT 324 checkpoint bundles (9m Random Forest thr 0.45: 127/200 = 63.5% vs. 62.0% hard soul-lead rule; 15m Logistic Regression thr 0.50: 136/200 = 68.0% vs. 64.0%; 20m Random Forest + growth thr 0.50: 136/200 = 68.0% vs. 72.5%) as historical reference calls. In the 22 Nov 2026 ICT 324 expanded main study (10,616 unique eligible matches: 5,879 fit / 1,961 val / 1,176 prev. eval. / 1,600* holdout), all six paired 95% intervals against the hard soul-lead rule span zero.'
  ]
};

const studyButtons = document.querySelectorAll('[data-study]');
studyButtons.forEach((button) => {
  button.addEventListener('click', () => {
    studyButtons.forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
    const entry = studies[button.dataset.study];
    if (!entry) return;
    const [heading, description] = entry;
    const titleEl = document.querySelector('#study-explorer-title');
    const bodyEl = document.querySelector('#study-explorer-body');
    if (titleEl) titleEl.textContent = heading;
    if (bodyEl) bodyEl.textContent = description;
  });
});

const search = document.querySelector('#reference-search');
if (search) {
  const headerSearch = document.querySelector('#project-search-input');
  const filter = document.querySelector('#reference-filter');
  const references = Array.from(document.querySelectorAll('#reference-list > li'));

  function filterReferences() {
    const query = search.value.trim().toLocaleLowerCase();
    if (headerSearch) headerSearch.value = search.value;
    let visible = 0;
    references.forEach((item) => {
      const matches = (item.textContent + ' ' + (item.dataset.topic || '')).toLocaleLowerCase().includes(query);
      item.hidden = !matches;
      if (matches) visible += 1;
    });
    const countEl = document.querySelector('#reference-count');
    if (countEl) {
      countEl.textContent = query
        ? 'Showing ' + visible + ' of ' + references.length + ' references.'
        : 'Showing all ' + references.length + ' references.';
    }
    const emptyEl = document.querySelector('#no-references');
    if (emptyEl) emptyEl.hidden = visible !== 0;
  }

  search.value = /^#ref-\d+$/.test(location.hash) ? '' : new URLSearchParams(location.search).get('q') || '';
  filterReferences();
  search.addEventListener('input', filterReferences);
  if (filter) {
    filter.addEventListener('submit', (event) => {
      event.preventDefault();
      filterReferences();
    });
    filter.addEventListener('reset', (event) => {
      event.preventDefault();
      search.value = '';
      filterReferences();
    });
  }
}
