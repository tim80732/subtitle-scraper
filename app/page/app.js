'use strict';
// Asks the app how things are every few seconds, and draws the page again when something changed.
// Names and texts from websites and files are only ever added as text, never as HTML.
const page = document.querySelector('#page'), lost = document.querySelector('#lost'), note = document.querySelector('#note');
const work = document.querySelector('#work');
let shown = '', timer = 0, noteTimer = 0;
const opened = new Set(), picked = {}, looks = {}, labelled = {}, answers = new Map();
const BIGGEST = 200 * 1024 * 1024;
let draft = null, solverDraft = null;  // what was typed in the settings but not saved yet

// --- small helpers ----------------------------------------------------------------------------
function el(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (name === 'key') node.dataset.key = value;
    else if (name in node) node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...kids.flat(5).filter(kid => kid || kid === 0));
  return node;
}
const sub = (...words) => el('div', { className: 'sub' }, words.flat().filter(Boolean).join(' · '));
const tag = (text, tone) => el('span', { className: 'tag ' + (tone || '') }, text);
const button = (text, act, props) => el('button', { type: 'button', onclick: act, key: text, ...props }, text);
// Next to each other in a wide window, below each other otherwise. In the page they stand in the order for a narrow one.
const wide = matchMedia('(min-width: 1000px)');
wide.addEventListener('change', () => refresh(true));
const columns = (...parts) => el('div', { className: 'cols' }, parts), part = (place, ...kids) => el('section', { className: 'part ' + place }, kids);
const tabs = (list, now) => el('div', { className: 'filter' }, list.map(([name, hash, count]) => el('a', { href: hash, key: 'tab' + name, ...(now === hash ? { 'aria-current': 'true' } : {}) }, name, count !== undefined && el('small', {}, String(count)))));
const amount = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`;
const two = number => String(Math.floor(number)).padStart(2, '0');
const clock = at => `${Math.floor(at / 3600)}:${two(at / 60 % 60)}:${two(at % 60)}`;
const tenths = at => { const all = Math.max(0, Math.round(at * 10)); return `${clock(Math.floor(all / 10))}.${all % 10}`; };

const numbers = (date, year) => `${date.getMonth() + 1}/${date.getDate()}${year ? `/${date.getFullYear()}` : ''}`;  // 12/26
function when(at, exact) {
  const date = new Date(at * 1000), time = date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === new Date().toDateString()) return time;
  return numbers(date) + (exact ? ' ' + time : '');
}
const site = (name, address, props) => el('a', { href: address, target: '_blank', rel: 'noopener', key: name, ...props }, name);
const SITES = {
  r3sub: title => 'https://r3sub.com/search.php?s=' + encodeURIComponent(title.imdb || title.search),
  SubHD: title => 'https://subhd.tv/search/' + encodeURIComponent(title.chinese || title.imdb || title.search),
  Zimuku: title => 'https://zimuku.org/search?q=' + encodeURIComponent(title.chinese || title.search),
};
const search = (name, title, props) => site(name, SITES[name](title), { key: name + title.id, 'aria-label': `Find ${title.name} on ${name}`, ...props });

// Which film this page is about. It stays in view while scrolling.
const film = data => el('div', { className: 'film' }, el('a', { className: 'button back', href: back.hash, key: 'back' }, `← ${NAMES[back.hash.replace(/^#\/?/, '')] || 'To do'}`), el('h2', {}, data.name), data.version && tag(data.version));

function say(text) {
  clearTimeout(noteTimer);
  note.textContent = text;
  note.hidden = false;
  noteTimer = setTimeout(() => { note.hidden = true; }, 7000);
}

async function call(address, given) {
  const more = given === undefined ? {} : { method: 'POST', headers: { 'X-Scraper': '1' }, body: given instanceof Blob ? given : JSON.stringify(given) };
  const response = await fetch(address, more);
  const data = await response.json().catch(() => ({ error: `The app answered with error ${response.status}` }));
  if (!response.ok) throw new Error(data.error);
  return data;
}

// A click that talks to the app: the button waits, problems are shown, and the page is brought up to date.
const does = work => async event => {
  const node = event.currentTarget;
  node.disabled = true;
  try {
    const text = await work();
    if (typeof text === 'string') say(text);
  } catch (error) {
    say(error instanceof TypeError ? "The app doesn't answer" : error.message);
  }
  node.disabled = false;
  refresh(true);
};

// --- pages ------------------------------------------------------------------------------------
const views = {
  home: { load: () => call('api/state'), draw: drawHome },
  lost: { load: () => call('api/state'), draw: drawLost },
  skipped: { load: () => call('api/state'), draw: drawSkipped },
  choose: { load: id => call(id ? 'api/title?id=' + id : 'api/state'), draw: (data, id) => (id ? drawTitle(data) : drawAction(data)) },
  label: {
    load: path => call(`api/label?path=${encodeURIComponent(path)}&turn=${(labelled[path] = labelled[path] || { turn: 0, answers: {} }).turn}`),
    draw: drawLabel, once: 'Reading a few lines from the video…',
  },
  delay: { load: () => call('api/timing?q=' + encodeURIComponent(delaySearch.words())), draw: drawDelay },
  uploads: { load: () => call('api/uploads'), draw: drawUploads },
  tools: { load: () => call('api/timing?q=' + encodeURIComponent(checkSearch.words())), draw: drawTiming },
  trimming: { load: () => call(`api/trimming?q=${encodeURIComponent(trimSearch.words())}&open=${[...opened].map(key => (/^(?:trim|find)(\d+)$/.exec(key) || [])[1]).filter(Boolean)}`), draw: drawTrimming },
  history: { load: () => call('api/history'), draw: drawHistory },
  settings: {
    load: () => call('api/state'), draw: drawSettings,
    matters: data => [data.options, data.jellyfin_about, data.plex_about, data.ai, data.solver, data.sonarr, data.radarr, data.counts.videos],
  },
};

function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  return [views[name] ? name : 'home', rest.filter(Boolean)];
}

// Pages about one title are opened from a list, and Back leads there again, to the same place on it.
const NAMES = { '': 'Overview', choose: 'To do', lost: 'Not found', skipped: 'Skipped', tools: 'Tools', trimming: 'Tools', delay: 'Tools', history: 'History', uploads: 'History', settings: 'Settings' };
const inside = hash => /^#\/(choose|label)\/./.test(hash);
let here = null, back = { hash: '#/choose', y: 0 }, restore = 0;

async function refresh(force) {
  clearTimeout(timer);
  const at = location.hash, [name, rest] = route(), view = views[name];
  try {
    const data = await view.load(...rest);
    if (at !== location.hash) return;
    lost.hidden = true;
    const now = at + JSON.stringify(view.matters ? view.matters(data) : data, (key, value) => (key === 'percent' || key === 'clock' ? undefined : value));
    const choosing = force !== true && document.activeElement && document.activeElement.classList.contains('clock');  // a list of times that is open now would close
    if ((force === true || now !== shown) && !choosing) {
      shown = now;
      page.classList.toggle('slim', inside(at));
      draw(view.draw(data, ...rest));
      if (restore) { scrollTo(0, restore); restore = 0; }
      light();
    }
    if (name === 'home') drawNow(data);
    if (name === 'trimming') moveTrims(data.trims);
    if (name === 'tools') moveCheck(data);
    if (rest.length && data.name) document.title = `${data.name} · Subtitle Scraper`;
    if (data.counts) everywhere(data);
  } catch (error) {
    if (at !== location.hash) return;
    if (error instanceof TypeError && error.message.match(/fetch|network|load/i)) lost.hidden = false;
    else {
      shown = '';
      draw([el('p', {}, error.message || 'Something went wrong'), el('div', { className: 'buttons' }, button('Try again', () => open()))]);
      if (!error.message || error instanceof TypeError) console.error(error);
      return;
    }
  }
  if (!view.once) timer = setTimeout(refresh, document.hidden ? 20000 : 2500);
}

// What every page shows: how many titles need the user, and what the app is doing.
let told = 0;
function everywhere(data) {
  told = Date.now();
  const { action } = sorted(data), badge = document.querySelector('#action');
  badge.textContent = action;
  badge.hidden = !action;
  if (!route()[1].length) document.title = (action ? `(${action}) ` : '') + 'Subtitle Scraper' + (data.name && ` · ${data.name}`);
  document.querySelector('#server').textContent = data.name;
  drawWork(data);
}

function keepUp() {  // pages that show something else ask for it now and then
  if (!document.hidden && Date.now() - told > 4000) call('api/state').then(everywhere).catch(() => {});
}

// Go to a page and show one title on it.
let spot = 0;
function jump(hash, title) {
  spot = title;
  allChanges();
  if (location.hash === hash) refresh(true);
  else location.hash = hash;
}

function light() {
  const node = spot && page.querySelector(`[data-title="${spot}"]`);
  spot = 0;
  if (!node) return;
  if (node.tagName === 'DETAILS') node.open = true;
  node.classList.add('found');
  node.scrollIntoView({ block: 'center' });
}

const draw = nodes => fill(page, nodes);

// A field that is being typed in must not be moved, not even for a moment, or a phone would close its keyboard. hold() puts
// something else in its place in the new page, and fill() then changes everything around it.
let held = null;
function hold(area) {
  if (!area.isConnected || !area.contains(document.activeElement)) return area;
  held = el('div');
  held.real = area;
  return held;
}

function fill(place, nodes) {  // the button that was just used keeps the focus
  const key = document.activeElement && document.activeElement.dataset.key, list = nodes.flat(5).filter(Boolean), slot = held;
  if (slot && (list.includes(slot) || list.some(node => node instanceof Node && node.contains(slot)))) {
    const fresh = [], old = [];
    held = null;
    for (let node = slot; node; node = node.parentNode) fresh.unshift(node);
    for (let node = slot.real; node && node !== place; node = node.parentNode) old.unshift(node);
    if (fresh.length === old.length) {
      fresh.forEach((node, depth) => {
        const all = depth ? [...fresh[depth - 1].childNodes] : list, at = all.indexOf(node), stays = old[depth];
        for (const other of [...stays.parentNode.childNodes]) if (other !== stays) other.remove();
        stays.before(...all.slice(0, at));
        stays.after(...all.slice(at + 1));
      });
      return;
    }
    if (list.includes(slot)) list[list.indexOf(slot)] = slot.real; else slot.replaceWith(slot.real);
  }
  place.replaceChildren(...list);
  const same = key && [...place.querySelectorAll('[data-key]')].find(node => node.dataset.key === key);
  if (same) same.focus({ preventScroll: true });
}

function open() {
  const [name] = route(), now = location.hash;
  if (inside(now) && here !== null && !inside(here)) back = { hash: here || '#/', y: scrollY };
  restore = here !== null && inside(here) && now === back.hash ? back.y : 0;
  here = now;
  if (now !== '#/history') allChanges();
  let tab = inside(now) ? back.hash.replace(/^#\/?/, '') || 'home' : name;
  if (['lost', 'skipped'].includes(tab)) tab = 'choose';  // these are filters there
  if (['trimming', 'delay'].includes(tab)) tab = 'tools';
  if (tab === 'uploads') tab = 'history';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.dataset.page === tab) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  shown = '';
  page.replaceChildren(el('p', { className: 'sub' }, views[name].once || 'Loading…'));
  scrollTo(0, 0);
  refresh();
}

// --- pieces -----------------------------------------------------------------------------------
function row(name, link, details, ...rest) {
  const words = link ? el('a', { className: 'name', href: link, key: link + name }, name) : el('div', { className: 'name' }, name);
  return el('div', { className: 'line wrap' }, el('div', { className: 'grow' }, words, sub(details)), rest);
}
const rows = (list, empty) => el('div', { className: 'rows' }, list.length ? list : el('div', { className: 'sub' }, empty));
const titleLink = id => '#/choose/' + id;
const named = title => title.name + (title.episodes ? ` · ${title.episodes}` : '');  // with the episodes, if it isn't the whole season
const goTo = (text, id) => button(text, () => { location.hash = titleLink(id); }, { key: text + id });
const large = text => text && text[0].toUpperCase() + text.slice(1);
const skip = title => button('Skip', does(async () => { await call('api/skip', { title }); return 'Skipped. You find it under Skipped'; }), { key: 'skip' + title });

// Where every title belongs: waiting and in progress come from the app, everything else is for the user or was not found.
function sorted(data) {
  const { progress } = data, moving = new Set([...progress.waiting, ...progress.now.map(run => run.title)]);
  const still = [...data.hand.titles, ...data.missing].filter(title => !moving.has(title.id)).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  const found = { choose: data.choose.filter(title => !moving.has(title.id)), unsure: [], replace: [], get: [], refused: [], skipped: [], unsearched: [], lost: [] };
  for (const title of still) {
    const links = (title.offers || []).length > 0 || (title.hd.links || []).length > 0;
    if (title.state === 'skipped') { found.skipped.push(title); continue; }
    if (title.undecided) found.unsure.push(title);
    if (title.other) found.replace.push(title);  // a title can be helped in several ways, and the user chooses one
    if (links) found.get.push(title);
    if (!title.undecided && !title.other && !links) found[title.refused ? 'refused' : title.searched || title.note ? 'lost' : 'unsearched'].push(title);
  }
  found.unsaved = data.library.reduce((sum, library) => sum + library.unsaved, 0);
  const titles = new Set([...found.choose, ...found.unsure, ...found.replace, ...found.get, ...found.refused].map(title => title.id));
  found.action = titles.size + data.labels.length + (found.unsaved ? 1 : 0);
  return found;
}

// --- the bar at the bottom --------------------------------------------------------------------
const STAGES = [['search', 'Search'], ['download', 'Download'], ['timing', 'Timing'], ['ai', 'AI'], ['done', 'Completed']];
const HOLD = 15000, holding = new Map(), SAVED = /^(Chinese(?: and English)?) saved from the video/;
let known = null, unfolded = false, showing = '', worked = '';

const steps = (names, now, look, part) => el('ol', { className: 'steps', 'aria-label': 'Stages' }, names.map((name, n) => el('li', {
  className: n < now ? 'did' : n === now ? look : '', style: `--part:${part || 45}%`, ...(n === now ? { 'aria-current': 'step' } : {}) }, el('span', {}, name))));

function stages(run) {  // a new video may have been trimmed before anything else
  const first = run.trimmed ? 1 : 0, names = [...(first ? ['Trim'] : []), ...STAGES.map(([, name]) => name)], at = first + STAGES.findIndex(([key]) => key === run.stage);
  if (first && innerWidth <= 620) names[5] = 'Done';
  if (run.state === 'done') return steps(names, names.length);
  if (run.state !== 'open') return steps(names, at, 'stuck');
  return steps(names, (run.steps[run.stage] || {}).at ? at + 1 : at, run.until || run.paused ? 'stuck' : 'doing');
}

const MARKS = { ok: ['✓', 'done'], look: ['!', 'needs you'], now: ['', 'now'], '': ['', 'not yet'] };
const across = count => Math.max(4, Math.ceil(count / Math.ceil(count / 6)));  // even lines of six at most, fewer if the window is narrow
const episodeList = run => el('ul', { className: 'epl', style: `--across:${across(run.episodes.length)}` }, run.episodes.map(one => el('li', { className: 'e-' + (one.look === 'now' && run.paused ? 'stop' : one.look || 'none') },
  el('i', { 'aria-hidden': 'true' }, MARKS[one.look][0]), one.look === 'look' ? el('a', { href: '#/choose', key: 'ep' + one.name, title: 'Show it in To do', onclick: event => { event.preventDefault(); fold(); jump('#/choose', run.title); } }, one.name) : one.name,
  el('span', { className: 'hide' }, ` ${MARKS[one.look][1]}`))));
const fold = () => { unfolded = false; };

// What the bar shows now, or nothing.
function doing(data) {
  const { progress } = data, all = new Map([...data.choose, ...data.hand.titles, ...data.missing].map(title => [title.id, title]));
  const jobs = data.library.flatMap(library => library.now), save = jobs.find(job => ['save', 'trimnew'].includes(job.kind)), still = data.library.find(library => library.paused);
  const ended = [...progress.ended.map(run => ({ key: `${run.id}@${run.ended}`, at: run.ended, run })),
    ...data.events.filter(event => SAVED.test(event.text)).map(event => ({ key: `${event.title}@${event.at}`, at: event.at, saved: event }))];
  for (const one of ended) if (known && !known.has(one.key) && progress.clock - one.at < 60) holding.set(one.key, { ...one, until: Date.now() + HOLD });
  known = new Set([...(known || []), ...ended.map(one => one.key)]);
  if (unfolded && holding.has(showing)) holding.get(showing).until = Date.now() + HOLD;  // not while it is being read
  for (const [key, one] of holding) if (one.until < Date.now() || one.run && progress.now.some(run => run.title === one.run.title)) holding.delete(key);  // or it goes on

  const next = progress.waiting.map(id => all.get(id)).filter(Boolean);
  const queue = next.length > 0 && ['Up next', [next.slice(0, 3).map(title => el('a', { className: 'go', href: titleLink(title.id), key: 'next' + title.id }, named(title))), next.length > 3 && sub(`and ${next.length - 3} more`)]];
  const hold = on => button(on ? 'Pause' : 'Resume', does(() => call('api/hold', { on })), { key: 'hold', className: on ? '' : 'main' });
  const pause = on => button(on ? 'Pause' : 'Resume', does(() => call('api/pause', { on })), { key: 'pause', className: on ? '' : 'main' });
  const nameOf = run => run.name + (run.episode || run.episodes.length === 1 ? ` · ${run.episode || run.episodes[0].name}` : '');
  const about = run => {
    const count = /^(\d+) found/.exec((run.steps.search || {}).text || ''), made = (run.steps.download || {}).text;
    return [made ? ['Subtitle', [made, ' ', count && el('span', { className: 'sub' }, run.nth ? `${run.nth} of ${count[1]} found` : count[0])]] : run.what && ['Now', large(run.what)],
      run.redo && ['Keeps', 'The subtitle you have, until you choose another'], run.episodes.length > 1 && ['Episodes', episodeList(run)]];
  };
  const saving = save && [save.heading, save.episode].filter(Boolean).join(' · ');

  const finished = one => {
    if (one.saved) return { key: one.key, dot: 'ok', name: one.saved.name, bar: steps(['Read video', 'Check language', 'Completed'], 3), side: tag('Added', 'ok'),
      facts: [['Subtitle', ['Built in ', el('span', { className: 'sub' }, SAVED.exec(one.saved.text)[1])]]], acts: button('Show history', () => { fold(); jump('#/history', one.saved.title); }) };
    const { run } = one, asks = run.asks > 0 || run.state === 'action', words = run.film ? 'To do' : `${run.asks} to do`;
    return { key: one.key, dot: run.state === 'done' ? 'ok' : 'warn', name: run.episodes.length === 1 ? nameOf(run) : run.name, version: run.version, bar: stages(run),
      side: [run.added > 0 && tag(run.film ? 'Added' : `${run.added} added`, 'ok'), asks && tag(run.asks ? words : 'To do', 'warn'), run.state === 'none' && tag('Not found')],
      facts: about({ ...run, what: '' }), acts: [asks && !run.episodes.some(episode => episode.look === 'look') && button('Show in To do', () => { fold(); jump('#/choose', run.title); }),
        run.added > 0 && button('Show history', () => { fold(); jump('#/history', run.title); })] };
  };
  const running = run => {
    const at = run.episodes.findIndex(episode => episode.name === run.episode);
    return { key: 'run' + run.title, dot: run.until ? 'warn' : '', name: nameOf(run), version: run.version, bar: stages(run), side: run.until ? tag('Waits', 'warn') : at >= 0 && run.episodes.length > 1 && `${at + 1} of ${run.episodes.length}`,
      facts: [run.until && ['Why', [run.why, sub(`Tries again at ${when(run.until, true)}`)]], ...about(run), saving && ['Also now', `${saving}: ${save.kind === 'trimnew' ? 'trimming' : 'reading the video'}`], queue],
      acts: run.until ? (run.kind === 'review' ? goTo('Decide myself', run.title) : tryNow()) : [['online', 'subhd'].includes(run.kind) && hold(!progress.held), run.kind !== 'add' && skip(run.title)] };
  };
  if (unfolded && holding.has(showing)) return finished(holding.get(showing));
  const run = progress.now.find(one => !one.until);
  if (run) return running(run);
  if (save && !still) {
    const trims = save.kind === 'trimnew', first = trims || save.trimmed ? ['Trim'] : [], part = trims ? wholeTrim(save) : save.percent;
    return { key: 'save' + save.path, name: saving, version: save.version, part, bar: steps([...first, 'Read video', 'Check language', 'Completed'], trims ? 0 : first.length + (save.percent >= 99 ? 1 : 0), 'doing', part),
      side: part !== null && part < 99 && el('span', { className: 'part' }, `${Math.round(part)}%`), facts: [trims ? ['Now', 'Leaving out sound and subtitles that you don\'t need'] : ['Subtitle', 'Built in'], queue], acts: pause(true) };
  }
  if (holding.size) return finished([...holding.values()].pop());
  if (progress.held) {
    const { stopped } = progress;
    return stopped ? { key: 'held', dot: 'warn', name: nameOf(stopped), version: stopped.version, bar: stages({ ...stopped, paused: true }), side: tag('Paused', 'warn'), facts: [...about({ ...stopped, paused: true }), queue], acts: [hold(false), skip(stopped.title)] }
      : { key: 'held', dot: 'warn', name: 'Searching is paused', side: tag('Paused', 'warn'), facts: [['Still on', 'New imports are searched as usual']], acts: hold(false) };
  }
  if (still) return { key: 'still', dot: 'warn', name: 'Reading videos is paused', side: tag('Paused', 'warn'), facts: [still.stopped && ['Why', still.stopped], ['Waits', 'Searching, until this goes on'], queue], acts: pause(false) };
  return progress.now.length ? running(progress.now[0]) : null;
}

function drawWork(data) {
  const now = doing(data), home = route()[0] === 'home';
  work.hidden = !now || home;
  if (!now || home) { showing = worked = ''; unfolded = false; return; }
  showing = now.key;
  const flip = () => { unfolded = !unfolded; worked = ''; drawWork(data); };
  const strip = el('div', { className: 'strip', onclick: event => { if (!event.target.closest('a, button')) flip(); } }, el('span', { className: `dot ${now.dot || ''}` }),
    el('div', { className: 'what' }, el('span', { className: 'name' }, now.name), now.version && el('span', { className: 'kind' }, now.version)), el('div', { className: 'side' }, now.side || ''),
    el('button', { type: 'button', className: 'tip-button', key: 'unfold', 'aria-expanded': String(unfolded), 'aria-label': unfolded ? 'Hide details' : 'Show details', onclick: flip }, el('i', { className: 'tip' })), now.bar);
  const more = unfolded && el('div', { className: 'more' }, el('dl', {}, now.facts.filter(Boolean).map(([label, value]) => [el('dt', {}, label), el('dd', {}, value)])), el('div', { className: 'acts' }, now.acts));
  const looks = [now.key, unfolded, strip, more].map(one => (one instanceof Node ? one.outerHTML.replace(/--part:\s*[\d.]+%/g, '').replace(/>\d+%</g, '><') : one)).join('|');
  if (looks !== worked) { worked = looks; fill(work, [strip, more]); return; }
  const part = work.querySelector('.part'), line = work.querySelector('.steps .doing');  // only the percentage changed, so buttons stay as they are
  if (part && now.part !== null && now.part !== undefined) { part.textContent = `${Math.round(now.part)}%`; if (line) line.style.setProperty('--part', `${now.part}%`); }
}
new ResizeObserver(() => document.documentElement.style.setProperty('--work', `${work.offsetHeight}px`)).observe(work);

// --- overview ---------------------------------------------------------------------------------
// The search in the library. Its field and results stay the same elements, so that typing isn't disturbed when the page is drawn again.
const hits = el('div', { className: 'hits' }), finder = el('input', { type: 'search', className: 'find', placeholder: 'Search your movies and shows', 'aria-label': 'Search your movies and shows',
  autocomplete: 'off', spellcheck: false, key: 'finder', oninput: () => { clearTimeout(typing); typing = setTimeout(findTitles, 200); } });
const seek = el('label', { className: 'seek' }, finder), library = el('div', {}, seek, hits);
seek.insertAdjacentHTML('afterbegin', '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.7 12.7 17 17"/></svg>');
let typing = 0;

async function findTitles() {
  const words = finder.value.trim(), fresh = document.querySelector('#fresh');
  if (fresh) fresh.hidden = Boolean(words);
  if (!words) { hits.replaceChildren(); return; }
  try {
    const { titles, more } = await call('api/library?q=' + encodeURIComponent(words));
    if (words !== finder.value.trim()) return;
    const act = (text, address, title, message) => button(text, does(async () => { const answer = await call(address, { title: title.id }); findTitles(); return message(answer); }), { key: text + title.id, 'aria-label': `${text}: ${title.name}` });
    const how = title => (title.good === title.total ? tag('Has Chinese', 'ok') : title.film ? tag('No Chinese', 'warn') : tag(`${title.good} of ${amount(title.total, 'episode')}`, 'warn'));
    fill(hits, [rows(titles.map(title => row(title.name, titleLink(title.id), [title.version, title.skipped && 'skipped', title.marks > 0 && 'has adverts or marks in it'], how(title),
      title.busy ? tag('Searching') : [title.marks > 0 && act('Clean up', 'api/clean', title, ({ files }) => `Cleaning up ${amount(files, 'file')}. You can undo it in History`),
        act('Find subtitle', 'api/find', title, () => (title.good === title.total ? 'Searching. The subtitle you have stays until you choose another' : 'It is searched next'))])),
    'Nothing in your library with that name.'), more > 0 && sub(`and ${more} more. Type more of the name`)]);
  } catch (error) { hits.replaceChildren(sub(error instanceof TypeError ? "The app doesn't answer" : error.message)); }
}

const day = at => {
  const date = new Date(at * 1000), ago = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(at * 1000).setHours(0, 0, 0, 0)) / 86400000);
  return ago === 0 ? 'Today' : ago === 1 ? 'Yesterday' : numbers(date, ago > 300);
};
const heads = (...names) => el('div', { className: 'hd' }, names.map(name => el('span', {}, name)));

function standing(entry, data, found) {  // how a new video is getting on
  const has = list => list.find(title => title.id === entry.id);
  if (entry.good === entry.total) return tag('Has Chinese', 'ok');
  if (has(found.skipped)) return tag('Skipped');
  if (data.progress.now.some(run => run.title === entry.id)) return tag('Searching', 'blue');
  if (data.progress.waiting.includes(entry.id)) return tag('Waiting');
  const asks = has([...found.choose, ...found.unsure, ...found.replace, ...found.get, ...found.refused]);
  if (asks) return tag(!asks.film && (asks.doubts || []).length ? `${asks.doubts.length} to do` : 'To do', 'warn');
  return has(found.lost) ? tag('Not found') : entry.good ? tag(`${entry.good} of ${entry.total}`) : tag('Waiting');
}

function drawHome(data) {
  const { progress, have, newest } = data, found = sorted(data), few = 10, all = opened.has('allnew'), words = Boolean(finder.value.trim());
  if (words) findTitles();
  const saving = data.library.some(library => library.now.some(job => ['save', 'trimnew'].includes(job.kind))), broken = data.library.some(library => !library.working);
  const number = (name, value, page, look) => el(page ? 'a' : 'div', page ? { href: page, key: 'number' + name } : {}, el('span', {}, name), el('b', { className: look && value ? 'amber' : '' }, value));
  const share = (name, done, total) => el('div', { className: 'big' }, el('span', {}, name), el('b', {}, done, ' ', el('small', {}, `/ ${total}`)), el('div', { className: 'meter' }, el('i', { style: `width:${total ? 100 * done / total : 0}%` })));
  const running = progress.now.length + (saving ? 1 : 0) + data.trims.filter(one => one.state === 'run').length + (data.check && data.check.state === 'run' ? 1 : 0);
  const fresh = entry => {
    const name = entry.name + (entry.episodes ? ` · ${entry.episodes}` : ''), more = { className: 'new', href: titleLink(entry.id), key: `new${entry.id}@${entry.at}` };
    return wide.matches ? el('a', more, el('span', { className: 't' }, name), el('span', { className: 'kind' }, entry.version), standing(entry, data, found), el('time', {}, day(entry.at)))
      : el('a', more, el('span', { className: 't' }, name, ' ', el('span', { className: 'kind' }, el('span', { className: 'small-only' }, day(entry.at) + (entry.version && ' · ')), entry.version)), standing(entry, data, found), el('time', {}, day(entry.at)));
  };
  drawNow(data);
  return [
    el('div', { className: 'sum' }, number('To do', found.action, '#/choose', true), number('In progress', running),
      number('Waiting', progress.waiting.length + data.trims.filter(one => one.state === 'plan').length), number('Skipped', found.skipped.length, '#/skipped'),
      share('Movies', have.films_done, have.films), share('Episodes', have.episodes_done, have.episodes)),
    broken && el('div', { className: 'card notice' }, 'The library is not being worked on', sub('Restart the container if this stays')),
    !data.counts.videos && el('div', { className: 'card notice' }, 'Getting to know your library first', sub('This can take a few minutes')),
    !data.options.search_new && el('div', { className: 'card notice' }, 'New videos are not searched by themselves', sub('You can switch that on in Settings')),
    columns(part('left', el('h3', {}, 'Progress'), nowBox, drawPlanned(data.trims)),
      part('right', el('h3', {}, 'Your library'), hold(library),
        el('div', { id: 'fresh', hidden: words }, el('h3', {}, 'New in your library'), el('div', { className: 'rows fresh' }, newest.length > 0 && heads(...(wide.matches ? ['Title', 'Version', 'Status', 'Added'] : ['Title', 'Status', 'Added'])),
          newest.length ? (all ? newest : newest.slice(0, few)).map(fresh) : sub('Movies and episodes that you add from now on are listed here'),
          newest.length > few && el('div', { className: 'line' }, button(all ? 'Show fewer' : 'Show more', () => { if (!opened.delete('allnew')) opened.add('allnew'); refresh(true); }, { className: 'plain', key: 'allnew' })))))),
  ];
}

// Everything that runs now, whatever part of the app does it.
const nowBox = el('div', { className: 'rows' });
let nowShown = '';
function drawNow(data) {
  const search = doing(data), check = data.check, jobs = [];
  if (search) {
    const more = opened.has('nowmore'), [first, ...rest] = [search.acts].flat(3).filter(Boolean), facts = (search.facts || []).filter(Boolean);
    jobs.push({ kind: search.key.startsWith('save') ? 'Subtitles in a new video' : 'Subtitle search', name: search.name, about: [search.version, typeof search.side === 'string' && search.side], tags: typeof search.side === 'string' ? '' : search.side, bar: search.bar, percent: search.part, act: [first,
      facts.length > 0 && el('button', { type: 'button', className: 'tip-button', key: 'nowmore', 'aria-expanded': String(more), 'aria-label': more ? 'Hide details' : 'Show details', onclick: () => { if (!opened.delete('nowmore')) opened.add('nowmore'); refresh(true); } }, chevron())],
    more: more && el('div', { className: 'facts' }, el('dl', {}, facts.map(([label, value]) => [el('dt', {}, label), el('dd', {}, value)])), rest.length > 0 && el('div', { className: 'acts' }, rest)) });
  }
  if (check) jobs.push({ kind: 'Timing check', ...checkJob(check) });
  for (const one of data.trims.filter(trim => ['run', 'done'].includes(trim.state))) jobs.push({ kind: 'Trimming', ...trimJob(one) });
  const blocks = jobs.length ? jobs.map(jobBlock) : [el('div', { className: 'now' }, el('div', { className: 'name idle' }, 'Nothing running'), sub('New videos start by themselves'))];
  const looks = blocks.map(block => block.outerHTML.replace(/--part:\s*[\d.]+%/g, '').replace(/\d+%/g, '')).join('|');
  if (looks !== nowShown || !nowBox.childNodes.length) { nowShown = looks; fill(nowBox, blocks); return; }
  jobs.forEach((job, n) => {  // only the percentage changed, so buttons stay as they are
    const node = nowBox.children[n], line = node.querySelector('.steps .doing');
    if (line && job.percent) line.style.setProperty('--part', `${job.percent}%`);
    node.querySelector('.about').textContent = [job.about].flat().filter(Boolean).join(' · ');
  });
}

const jobBlock = ({ kind, name, about, tags, bar, names, at = -1, percent, act, id, more }) => el('div', { className: 'now', ...(id ? { 'data-trim': id } : {}) },
  el('div', { className: 'line' }, el('div', { className: 'grow' }, kind && el('div', { className: 'sort' }, kind), el('div', { className: at < 0 && !bar && !act ? 'name idle' : 'name' }, name), el('div', { className: 'sub about' }, [about].flat().filter(Boolean).join(' · ')), tags && el('div', { className: 'tagline' }, tags)), act),
  bar || names && steps(names, at, 'doing', percent || 1), more);

// --- trimming on the overview -----------------------------------------------------------------
const TRIMMING = ['Copy', 'Check', 'Replace', 'Completed'], TRIM_STAGES = ['copy', 'check', 'replace'];
const wholeTrim = job => ({ copy: 0.4 * job.percent, check: 40 + 0.6 * job.percent, replace: 99 }[job.stage] || 0);  // writing the copy is the smaller part
const TIMES = Array.from({ length: 48 }, (_, n) => `${two(n / 2)}:${n % 2 ? '30' : '00'}`);
const dayOf = time => (time < '06:00' ? 'Tonight' : time > new Date().toTimeString().slice(0, 5) ? 'Today' : 'Tomorrow');
const timePicker = (value, key, set) => el('span', { className: 'when' }, el('span', {}, dayOf(value)), el('select', { className: 'clock', key, 'aria-label': 'Start time', onchange: async event => {
  const field = event.target;
  field.blur();
  field.previousSibling.textContent = dayOf(field.value);
  try { await set(field.value); } catch (error) { say(error.message); }
  refresh(true);
} }, [...new Set([...TIMES, value])].sort().map(time => el('option', { value: time, selected: time === value }, time))));
const moveTrim = one => timePicker(one.time, 'at' + one.title, async at => { await call('api/trim/move', { title: one.title, at }); say(`Starts ${dayOf(at).toLowerCase()} at ${at}`); });
const startTrim = (one, name = 'Start now') => button(name, does(async () => { await call('api/trim/move', { title: one.title, at: '' }); return 'It starts as soon as nothing else is being trimmed'; }), { key: 'start' + one.title, 'aria-label': `${name}: ${one.name}` });
const cancelTrim = one => button(one.state === 'run' ? 'Stop' : 'Cancel', does(async () => { await call('api/trim/cancel', { title: one.title }); return one.state === 'stuck' ? 'Taken off the list' : one.done ? `Stopped. ${amount(one.done, 'video')} ${one.done === 1 ? 'was' : 'were'} already done` : 'Nothing was removed'; }),
  { key: 'cancel' + one.title, 'aria-label': `${one.state === 'run' ? 'Stop' : 'Cancel'}: ${one.name}` });

// Remove 3 tracks, Add 1 track, Add 1 and remove up to 3 tracks. even: every video has as many
const trackWords = (number, even) => (even ? '' : 'up to ') + amount(number, 'track');
const trimWork = (add, gone, even) => (add && gone ? `Add ${add} and remove ${trackWords(gone, even)}` : add ? `Add ${amount(add, 'track')}` : `Remove ${trackWords(gone, even)}`);
// How many tracks go from one video at most, and from how many videos, for what is ticked now
function reckon(title, gone, adds) {
  if (!title.alike) return { most: title.count, even: title.even, videos: title.touched };
  const sdh = 'subtitle: English (SDH)', plain = 'subtitle: English', found = title.alike.map(one => ({ add: adds.some(key => one[key]), videos: one.videos,
    tracks: gone.reduce((sum, key) => sum + (key === sdh && !one.has[plain] && !gone.includes(plain) && !(one.en && adds.includes('en')) ? 0 : one.has[key] || 0), 0) }));
  return { most: Math.max(0, ...found.map(one => one.tracks)), even: new Set(found.map(one => one.tracks).filter(Boolean)).size < 2, videos: found.reduce((sum, one) => sum + (one.tracks || one.add ? one.videos : 0), 0) };
}
const trimAbout = one => (one.state === 'done' ? 'Trimmed' : one.waits ? 'Waits while someone is watching' : one.total > 1 ? `Video ${Math.min(one.total, one.done + 1)} of ${one.total}` : one.add ? trimWork(one.add, one.count, true) : `${amount(one.count, 'track')} to remove`);
const trimJob = one => ({ name: one.name, about: trimAbout(one), names: TRIMMING, at: one.state === 'done' ? 4 : Math.max(0, TRIM_STAGES.indexOf(one.stage)), percent: one.percent, id: one.title, act: one.state === 'run' && cancelTrim(one) });

function drawPlanned(trims) {
  const plans = trims.filter(one => ['plan', 'stuck'].includes(one.state));
  return plans.length > 0 && [el('h3', {}, 'Planned'), el('div', { className: 'rows' }, plans.map(one => el('div', { className: 'plans' }, el('div', { className: 'name' }, one.name),
    one.state === 'stuck' ? el('div', { className: 'sub wrong' }, `Not trimmed${one.total > 1 ? ` (${amount(one.total, 'video')})` : ''}: ${one.note}`)
      : sub(one.add ? [trimWork(one.add, one.count, one.even), one.total > 1 && amount(one.total, 'video')] : `${trackWords(one.count, one.even)} from ${one.total > 1 ? 'each of ' : ''}${amount(one.total, 'video')}`, `about ${one.minutes} min`, one.waits && 'waits while someone is watching'),
    el('div', { className: 'plan' }, one.state === 'stuck' ? startTrim(one, 'Try again') : one.timed ? moveTrim(one) : tag('Up next'), one.timed && startTrim(one), cancelTrim(one)))))];
}

function drawFinished(finished) {
  const time = at => (day(at) === 'Today' ? new Date(at * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : day(at));
  const about = one => [one.videos > 1 && amount(one.videos, 'episode'), one.count > 0 && `${one.same ? '' : 'up to '}${amount(one.count, 'track')} removed${one.videos > 1 ? ' from each' : ''}`, one.added.length > 0 && `${one.added.join(' and ')} put into the video`].filter(Boolean).join(', ');
  return finished.length > 0 && [el('h3', {}, 'Last finished'), el('div', { className: 'rows' }, finished.map(one => el('div', { className: 'pair' }, el('div', { className: 'grow' }, one.name, sub(large(about(one)))), el('time', {}, time(one.at)))),
    el('div', { className: 'pair' }, el('a', { href: '#/history', key: 'morefinished', onclick: () => { kindShown = 'trimmed'; historySearch.clear(); } }, 'Show more in History')))];
}

function moveTrims(trims) {  // only the percentage changed, so everything else stays as it is
  for (const one of trims.filter(one => one.state === 'run')) {
    const node = page.querySelector(`[data-trim="${one.title}"]`), line = node && node.querySelector('.steps .doing');
    if (line) line.style.setProperty('--part', `${one.percent || 1}%`);
  }
}

const tryNow = () => button('Try now', does(() => call('api/resume', {})), { key: 'trynow' });
const offerLink = (offer, text, props) => site(text, offer.address, { key: offer.address, title: offer.title, ...props });

// --- to do ------------------------------------------------------------------------------------
function filter(data, now) {
  const { action, lost, unsearched, skipped } = sorted(data);
  return tabs([['Needs you', '#/choose', action], ['Not found', '#/lost', lost.length + unsearched.length], ['Skipped', '#/skipped', skipped.length]], now);
}

function drawAction(data) {
  const found = sorted(data), { until, why } = data.hand, few = 8;
  const section = (name, words, content) => [el('h3', {}, name), words && el('p', { className: 'sub intro' }, words), content];
  const short = (key, list, draw) => el('div', { className: 'rows hand' }, (opened.has(key) ? list : list.slice(0, few)).map(draw), list.length > few && el('div', { className: 'line' },
    button(opened.has(key) ? 'Show fewer' : `Show all ${list.length}`, () => { if (!opened.delete(key)) opened.add(key); refresh(true); }, { className: 'plain', key })));
  // a title that only waits for a decision doesn't need another subtitle
  const decided = title => !((title.doubts || []).length && title.doubts.length >= title.count);
  const replace = found.replace.filter(decided), get = found.get.filter(decided), files = drawFiles(data, found), problems = data.events.filter(event => event.tone === 'bad' && event.at > Math.max(data.seen, data.progress.clock - 86400));
  const both = new Set(replace.filter(title => get.includes(title)).map(title => title.id)), shut = until > 0 && get.some(title => (title.offers || []).length);
  return [
    filter(data, '#/choose'), columns(part('right',
    !found.action && !files && !data.unread.length && !problems.length && rows([], 'Nothing right now.'),
    found.unsure.length + found.choose.length > 0 && section('Your choice', '', short('allchoice', [...found.unsure, ...found.choose], drawChoice)),
    replace.length > 0 && section('Replace the video', 'Other episodes of the same season have Traditional Chinese inside the video. Search for these episodes in Sonarr (Interactive Search) and take the release named here. The app saves the Chinese after the import.',
      short('allreplace', replace, title => drawReplace(title, both.has(title.id)))),
    get.length > 0 && section(replace.length ? 'Or get a subtitle' : 'Get a subtitle', 'Found on a site that only lets people download. Open the page, download, and drop the file here as it is.', [
      shut && el('div', { className: 'line intro' }, el('div', { className: 'grow' }, sub(why, `Tries again by itself at ${when(until, true)}`)), tryNow()),
      short('allget', get, drawGet)]),
    found.refused.length > 0 && section('Found, but nothing fits', 'Downloads were checked and refused. Look at them, or skip the title.',
      short('allrefused', found.refused, title => row(named(title), titleLink(title.id), [title.version, title.note], goTo('Look', title.id), skip(title.id)))),
    data.labels.length > 0 && section('Which Chinese is this?', '', rows(labelRows(data.labels))),
    found.unsaved > 0 && section('Ready to be saved from the video', '', rows([row(amount(found.unsaved, 'video'), '', ['Has a built-in subtitle without a file next to it. New imports are done by themselves'],
      button('Save them', does(async () => { await call('api/save', {}); return 'Added to the work list'; }), { key: 'save' }))])),
    data.unread.length > 0 && section("Can't be read", '', rows(data.unread.map(video => row(video.name, '', [video.why])))),
    problems.length > 0 && [el('div', { className: 'head' }, el('h3', {}, 'Went wrong in the last day'), button('Remove', does(() => call('api/dismiss', {})), { key: 'seen', 'aria-label': 'Remove these messages' })),
      rows(problems.map(event => row(event.name, event.title && titleLink(event.title), [event.text, when(event.at, true)])))]),
    part('left', drawDrop(), files && section('Files that need a look', '', files))),
  ];
}

function drawChoice(title) {  // one block for a season, with only the episodes that need a decision
  const few = 6, doubts = title.doubts || [], key = 'doubts' + title.id, list = opened.has(key) ? doubts : doubts.slice(0, few), short = why => large(why.replace(/^It (?=mostly)/, ''));
  return el('div', { className: 'block', 'data-title': title.id }, el('div', { className: 'line' }, el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'choice' + title.id }, doubts.length && !title.film ? title.name : named(title)),
    sub(title.version, !title.film && doubts.length > 0 && `${amount(doubts.length, 'episode')} to choose`, title.why)), goTo(doubts.length ? 'Compare' : 'Choose', title.id)),
  title.film ? doubts.slice(0, 1).map(one => sub(short(one.why))) : list.map(one => el('div', { className: 'sub' }, el('b', {}, one.name), ` · ${short(one.why)}`)),
  doubts.length > few && !title.film && button(opened.has(key) ? 'Show fewer' : `Show all ${doubts.length}`, () => { if (!opened.delete(key)) opened.add(key); refresh(true); }, { className: 'plain', key }));
}

function drawFiles(data, found) {  // the files of the last day that the app couldn't use, those for one title together
  const told = new Set([...found.unsure, ...found.choose, ...found.refused].map(title => title.id)), groups = new Map();
  for (const one of data.hand.dropped) {
    if (['added', 'busy'].includes(one.state) || one.state === 'look' && told.has(one.title)) continue;
    const key = one.title ? `${one.title} ${one.text}` : one.id;
    groups.set(key, [...(groups.get(key) || []), one]);
  }
  return groups.size > 0 && rows([...groups.values()].map(same => drawDropped(same[0], data, same)));
}

function drawReplace(title, both) {
  const { other } = title, group = made => made.group || 'a release without a group in its name', groups = other.good.flatMap((made, n) => [n > 0 && ' or ', el('b', {}, made.group)]);
  return el('div', { className: 'line wrap', 'data-title': title.id }, el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'replace' + title.id }, named(title)),
    sub(`You have ${other.now.map(group).join(' and ')}`, other.now[0].version),
    el('div', { className: 'sub' }, 'Look for ', groups, both && ' · a subtitle is listed below too')),
  other.link && site('Open in Sonarr', other.link, { className: 'button', key: 'sonarr' + title.id, 'aria-label': `Open ${title.name} in Sonarr` }), skip(title.id));
}

function drawGet(title) {
  const r3 = title.offers || [], hd = title.hd.links || [], first = r3[0], more = [...r3.slice(1).map(offer => [offer, `r3sub, ${offer.about}`]), ...(first ? hd.map(link => [link, `SubHD, ${link.title}`]) : []),
    ...(title.hd.more || []).map(link => [link, ['SubHD', link.label].filter(Boolean).join(', ')])], open = 'more' + title.id, many = !first && hd.length > 4;  // these get a line of their own
  const go = (text, address, details) => site(text, address, { className: 'button', key: address, title: details, 'aria-label': `${text}: ${title.name}` });
  return el('div', { className: 'line wrap', 'data-title': title.id }, el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'get' + title.id }, named(title)),
    sub(!title.film && !title.episodes && (first || !/^\d+ of/.test(title.hd.about)) && `${amount(title.count, 'episode')} without Chinese`, first ? first.about : title.hd.about),
    many && el('div', { className: 'buttons' }, hd.map(link => go(link.label, link.address, link.title))),
    more.length > 0 && el('details', { open: opened.has(open), ontoggle: event => { if (event.target.open) opened.add(open); else opened.delete(open); } }, el('summary', { key: open }, amount(more.length, 'other')),
      more.map(([offer, text]) => el('div', { className: 'sub' }, site(text, offer.address, { key: 'm' + offer.address }), ' ', offer.title !== text && offer.title)))),
  first ? go('Open on r3sub', first.address, first.title) : !many && hd.map(link => go(link.label, link.address, link.title)));
}

const drawDrop = () => [el('h3', {}, 'Drop your downloads'), el('div', { className: 'dropping' }, dropBox('Drop files here, or click to choose', 'The app finds out which title each file is for. zip, rar, 7z, sup, srt or ass', dropAll, true))];

// --- not found, and skipped -------------------------------------------------------------------
const place = title => [title.version, !title.film && !title.episodes && (title.count === title.total ? `all ${amount(title.total, 'episode')}` : `${title.count} of ${amount(title.total, 'episode')}`)];
const searchFor = titles => call('api/search', { titles: titles.map(title => title.id) });
const again = (title, text) => button(text, does(async () => { await searchFor([title]); return 'It is searched next'; }), { key: 'search' + title.id });
const large2 = { className: 'button' };

function drawLost(data) {
  const { lost, unsearched } = sorted(data), { r3sub, subhd } = data.options;
  return [
    filter(data, '#/lost'), columns(part('right',
    lost.length > 0 && [el('h3', {}, `Nothing on r3sub${subhd ? ' or SubHD' : ''}`), el('div', { className: 'rows' }, lost.map(title => row(named(title), titleLink(title.id),
      [...place(title), !(title.hd || {}).at && subhd && 'SubHD not searched yet', title.again > 0 && `next try ${when(title.again)}`], !subhd && search('SubHD', title, large2), search('Zimuku', title, large2), r3sub && again(title, 'Search again'), skip(title.id))))],
    unsearched.length > 0 && [el('div', { className: 'head' }, el('h3', {}, 'Not searched yet'), r3sub && unsearched.length > 1 && button(`Search all ${unsearched.length}`, does(async () => {
      await searchFor(unsearched);
      return 'Searching. You can follow it in the bar below';
    }), { key: 'all' })), rows(unsearched.map(title => row(named(title), titleLink(title.id), place(title), r3sub && again(title, 'Search'), skip(title.id))))],
    !lost.length && !unsearched.length && rows([], 'Nothing here.')), part('left', drawDrop())),
  ];
}

function drawSkipped(data) {
  const { skipped } = sorted(data);
  return [filter(data, '#/skipped'), columns(part('right', rows(skipped.map(title => row(named(title), titleLink(title.id), place(title), search('SubHD', title, large2), search('Zimuku', title, large2), data.options.r3sub && again(title, 'Search'))),
    'Nothing here. Titles you skip are not searched or counted any more.')),
  part('left', drawDrop(), skipped.length > 0 && el('p', { className: 'sub', style: 'margin-top:10px' }, 'A file you drop is used for a skipped title too. Search takes the title off this list.')))];
}

function drawDropped(one, data, same) {
  const all = [...data.hand.titles, ...data.choose, ...data.missing].sort((a, b) => a.name.localeCompare(b.name));
  return row(one.name, one.title && titleLink(one.title), [same.length > 1 && amount(same.length, 'file'), one.text], one.state === 'problem' ? tag("Can't be used", 'bad') : '',
    one.state === 'look' ? [tag('Not added', 'warn'), button('Look', () => { location.hash = titleLink(one.title); }, { key: `look${one.id}-${one.title}` })] : '',
    one.state === 'ask' ? el('select', { 'aria-label': 'What is this file for?', key: 'for' + one.id, onchange: async event => {
      try { await call('api/assign', { drop: one.id, title: Number(event.target.value) }); } catch (error) { say(error.message); }
      refresh(true);
    } }, el('option', { value: '' }, 'What is this for?'), all.map(title => el('option', { value: title.id }, title.name))) : '',
    button('Remove', does(() => call('api/dismiss', { drops: same.map(file => file.id) })), { key: 'dismiss' + one.id, 'aria-label': `Remove ${one.name} from this list` }));
}

async function dropAll(files) {
  let good = 0;
  for (const [n, file] of files.entries()) {
    say(files.length > 1 ? `Uploading ${n + 1} of ${files.length}…` : 'Uploading…');
    try {
      if (file.size > BIGGEST) throw new Error(`${file.name} is too big for a subtitle`);
      await call('api/drop?name=' + encodeURIComponent(file.name), file);
      good += 1;
    } catch (error) { say(error instanceof TypeError ? "The app doesn't answer" : error.message); }
    refresh(true);
  }
  if (good && good === files.length) say(`Checking ${good === 1 ? 'your file' : `your ${good} files`}`);
}

function dropBox(text, more, send, many) {
  const box = el('label', { className: 'drop' }, text, sub(more),
    el('input', { type: 'file', multiple: Boolean(many), accept: '.srt,.ass,.ssa,.sup,.zip,.rar,.7z', key: 'file', onchange: event => send([...event.target.files]) }));
  box.ondragover = event => { event.preventDefault(); box.classList.add('over'); };
  box.ondragleave = () => box.classList.remove('over');
  box.ondrop = event => { event.preventDefault(); box.classList.remove('over'); send([...event.dataTransfer.files]); };
  return box;
}

const labelRows = videos => videos.map(video => row(video.name, '',
  [video.ask === 'taiwan' ? 'Has several Traditional tracks. Which one is Taiwanese?' : "Has a Chinese track that doesn't say which Chinese it is"], tag('Check label', 'warn'),
  button('Look', () => { location.hash = `#/label/${encodeURIComponent(video.path)}`; }, { key: 'label' + video.path })));

// --- choosing ---------------------------------------------------------------------------------
function drawTitle(title) {
  const usable = title.candidates.find(candidate => candidate.usable) || title.candidates[0];
  const chosen = title.candidates.find(candidate => candidate.id === picked[title.id]) || usable;
  const what = title.film ? 'video' : 'season', problems = title.videos.filter(video => video.problem);
  const missing = title.videos.length - problems.length;
  const compared = title.compared.length && `timing compared with ${title.compared.map(name => (name === 'English' ? 'the built-in English' : name)).join(' and ')}`;
  const go = (text, address, given, message, leave) => button(text, does(async () => { await call(address, given); if (leave) location.hash = back.hash; return message; }));
  const parts = [
    film(title),
    sub(title.redo ? 'looking for another subtitle' : missing > 0 && (title.film ? 'no Chinese yet' : `${amount(missing, 'episode')} without Chinese`), compared),
    problems.map(video => el('p', { className: 'sub' }, title.film ? video.problem : `${video.name}: ${video.problem}`)),
    title.film && title.videos[0] && sub(title.videos[0].file),
  ];
  parts.push(title.labels.length && el('div', { className: 'rows buttons' }, labelRows(title.labels)));
  if (!title.videos.length) {
    if (title.labels.length) return parts;
    parts.push(el('p', { className: 'buttons' }, title.reading ? "The AI still has to look at a Chinese track in here." : 'Chinese is in place here.'),
      el('div', { className: 'buttons' }, !title.busy && go('Find subtitle', 'api/find', { title: title.id }, 'Searching. The subtitle you have stays until you choose another'),
        title.marks > 0 && go('Clean up', 'api/clean', { title: title.id }, 'Cleaning up. You can undo it in History')),
      title.marks > 0 && sub('It has adverts or marks of whoever made it in it. Clean up takes only those out'),
      drawUpload(title));
    return parts;
  }
  if (title.busy) parts.push(el('div', { className: 'card buttons' }, el('div', { className: 'grow' }, title.busy === 'waiting' ? 'Waiting for its turn…' : title.busy[0].toUpperCase() + title.busy.slice(1) + '…')));
  if (title.state === 'saving') parts.push(el('div', { className: 'card buttons' }, 'Saving next to the video…'));
  if (!title.candidates.length && !title.busy) parts.push(el('div', { className: 'card buttons' }, title.note || 'Not searched yet.'));

  parts.push(el('div', { role: 'radiogroup', 'aria-label': 'Subtitles found' }, title.candidates.map(candidate => el('label', { className: 'card choice' },
    el('input', { type: 'radio', name: 'candidate', checked: candidate === chosen, key: 'pick' + candidate.id, onchange: () => { picked[title.id] = candidate.id; refresh(true); } }),
    el('div', { className: 'grow' },
      el('div', { className: 'title' }, candidate.heading, tag(candidate.tag, candidate.tone)),
      sub(candidate.summary), candidate.lines.map(line => sub(line)), sub(others(title, candidate)), sub(candidate.file),
      candidate.address && el('a', { className: 'sub', href: candidate.address, target: '_blank', rel: 'noopener', key: 'site' + candidate.id }, candidate.title || 'Show on r3sub'))))));

  if (chosen) parts.push(title.film ? [el('h3', {}, 'Preview'), drawPreview(title, chosen, chosen.episodes[0])] : drawEpisodes(title, chosen));
  parts.push(el('div', { className: 'buttons' },
    chosen && (title.film || chosen.clear > 1) && el('button', {
      type: 'button', className: 'main', key: 'use', disabled: !chosen.usable || title.state === 'saving',
      onclick: does(async () => { await call('api/use', { candidate: chosen.id }); return 'Saving it next to the video'; }),
    }, title.film ? 'Use this one' : `Use the ${chosen.clear} that clearly fit`),
    !title.busy && go(title.searched ? 'Look for more' : 'Search r3sub', 'api/search', { titles: [title.id] }, 'Searching'),
    title.state !== 'skipped' && go(title.redo ? 'Keep what I have' : `Skip this ${what}`, 'api/skip', { title: title.id }, title.redo ? 'Nothing was changed' : 'Skipped. You find it under Skipped', !title.redo)));
  if (title.film && chosen && !chosen.usable) parts.push(sub("This one doesn't seem to fit your version. Choose another, or look at the lines above and use it anyway."));
  parts.push(drawUpload(title));
  return parts;
}

function others(title, candidate) {  // the episodes that a season pack can't help with
  if (title.film || !candidate.usable) return '';
  const good = new Set(candidate.episodes.filter(episode => ['fits', 'unsure'].includes(episode.verdict)).map(episode => episode.path));
  const names = title.videos.filter(video => !good.has(video.path)).map(video => video.name.split(' ').pop());
  return names.length && `Not for ${names.slice(0, 8).join(', ')}${names.length > 8 ? ` and ${names.length - 8} more` : ''}`;
}

function remembered(address) {  // these answers never change while the page is open, and may take a few seconds
  if (answers.size > 80) answers.clear();
  if (!answers.has(address)) answers.set(address, call(address).catch(error => { answers.delete(address); throw error; }));
  return answers.get(address);
}

const LOOKS = { fits: ['Timing fits', 'ok'], mostly: ['Mostly fits', 'warn'], part: ['Part missing', 'warn'], vague: ['Not clear', 'warn'], no: ["Doesn't fit", 'bad'] };
function drawEpisodes(title, candidate) {  // every episode by itself, those that are worth a look first
  const order = Object.keys(LOOKS), all = [...candidate.episodes].sort((a, b) => order.indexOf(a.look) - order.indexOf(b.look) || a.path.localeCompare(b.path));
  const first = all.filter(one => one.look !== 'no'), rest = all.length - first.length, key = 'rest' + candidate.id, list = !first.length || opened.has(key) ? all : first;
  const flip = name => () => { if (!opened.delete(name)) opened.add(name); refresh(true); };
  return [el('h3', {}, 'Episodes'), el('div', { className: 'rows' }, list.map(one => {
    const number = one.name.split(' ').pop(), look = `look${candidate.id}${one.path}`, anyway = one.look === 'no' ? 'Use anyway' : 'Use';
    return el('div', { className: 'episode' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, el('div', { className: 'what' }, el('b', {}, number), tag(...LOOKS[one.look])), sub(one.words)),
      el('div', { className: 'acts' }, button(opened.has(look) ? 'Close' : 'Look', flip(look), { key: look, 'aria-label': `${opened.has(look) ? 'Close' : 'Look at'} ${number}` }),
        button(anyway, does(async () => { await call('api/use', { candidate: candidate.id, path: one.path }); return `Saving ${number} next to the video`; }),
          { key: 'use' + look, 'aria-label': `${anyway} for ${number}`, disabled: title.state === 'saving' }))),
    opened.has(look) && drawPreview(title, candidate, one));
  }), first.length > 0 && rest > 0 && el('div', { className: 'line' }, button(opened.has(key) ? 'Show fewer' : `Show more (${amount(rest, 'episode')})`, flip(key), { className: 'plain', key })))];
}

function drawPreview(title, candidate, episode) {
  const good = one => ['fits', 'unsure'].includes(one.verdict);
  const which = `candidate=${candidate.id}&path=${encodeURIComponent(episode.path)}`;
  const look = looks[which] = looks[which] || { checks: false, turn: 0, open: new Set() };
  const box = el('div', { className: 'card' });
  const tab = (text, checks) => button(text, () => { look.checks = checks; show(); }, { 'aria-pressed': String(look.checks === checks) });
  const failed = error => el('p', { className: 'sub' }, error instanceof TypeError ? "The app doesn't answer" : error.message);

  function show() {
    const inside = el('div', {}, el('p', { className: 'sub' }, look.checks ? 'Comparing again…' : 'Reading these lines from the video…'));
    const wanted = [look.checks, look.turn].join();
    fill(box, [el('div', { className: 'tabs' }, tab('Lines', false), tab('All checks', true)), inside, title.film && !good(episode) && useAnyway()]);
    (look.checks ? remembered('api/checks?' + which).then(drawChecks) : remembered(`api/preview?${which}&turn=${look.turn}`).then(drawLines))
      .catch(error => [failed(error)]).then(nodes => { if (wanted === [look.checks, look.turn].join()) fill(inside, nodes); });
  }

  const drawLines = found => [
    sub(found.changed),
    sub(found.source ? 'Times are after this change. Both lines should mean the same and start together.'
      : 'This video has no subtitle inside to compare with. Play it at one of these moments to be sure.'),
    found.unread && sub("The built-in lines couldn't be read just now, so only their times are shown."),
    drawPairs(found),
    found.others && el('div', { className: 'buttons' }, button('Show other lines', () => { look.turn += 1; show(); })),
  ];

  function drawChecks(parts) {
    const count = state => parts.filter(part => part.state === state).length, bad = count('no') + count('shift');
    return [
      sub([`${count('match')} of ${amount(parts.length, 'part')} match`, bad && `${bad} ${bad === 1 ? "doesn't" : "don't"}`,
        count('few') && `${count('few')} with too little Chinese to compare`, count('none') && `${count('none')} without any Chinese`]),
      sub('Together they cover nearly the whole video. Open one to see its lines.'),
      good(episode) && bad > 0 && sub('A part or two can differ in a good subtitle, for example where a song is only in one language.'),
      parts.map(part => {
        const tone = { match: ['Matches', 'ok'], few: ['Too little to compare', ''], none: ['No Chinese', 'warn'], no: ["Doesn't match", 'bad'],
          shift: [`Fits ${Math.abs(part.shift).toFixed(1)} s ${part.shift < 0 ? 'earlier' : 'later'}`, 'bad'] }[part.state];
        const lines = el('div', {}, el('p', { className: 'sub' }, 'Reading these lines from the video…')), open = () => {
          remembered(`api/preview?${which}&from=${part.at}&to=${part.end}`).then(found => fill(lines, [drawPairs(found)]), error => fill(lines, [failed(error)]));
        };
        if (look.open.has(part.at)) open();
        return el('details', { open: look.open.has(part.at), ontoggle: event => {
          if (event.target.open === look.open.has(part.at)) return;
          if (event.target.open) { look.open.add(part.at); open(); } else look.open.delete(part.at);
        } }, el('summary', { key: 'part' + part.at }, el('span', { className: 'grow' }, `${clock(part.at)} to ${clock(part.end)}`,
          part.english !== null && sub(`${part.english} built-in, ${part.chinese} Chinese`)), tag(...tone)), lines);
      }),
    ];
  }

  function useAnyway() {
    return el('div', { className: 'anyway' }, sub([episode.jump ? `The timing jumps at about ${episode.jump}` : "The timing doesn't match what is said",
      episode.points && `${episode.good} of ${episode.points} checks match`]),
    el('div', { className: 'buttons' }, button('Use anyway', does(async () => {
      await call('api/use', { candidate: candidate.id, path: episode.path });
      return 'Saving it next to the video';
    }), { key: 'anyway', disabled: title.state === 'saving' })));
  }

  show();
  return box;
}

function drawPairs({ lines, source }) {  // built-in lines next to the Chinese, with when each starts
  if (!lines.length) return el('p', { className: 'sub' }, 'No lines here.');
  const words = (text, png, name, none) => (png ? el('span', { className: 'shot' }, el('img', { src: 'data:image/png;base64,' + png, alt: name + ' subtitle, as a picture' }))
    : el('p', { className: text ? '' : 'sub' }, text || none));
  const apart = off => {
    const far = Math.abs(off).toFixed(1);
    return far === '0.0' ? tag('on time', 'ok') : tag(`${far} s ${off < 0 ? 'early' : 'late'}`, far <= 0.5 ? 'ok' : far <= 1 ? '' : 'warn');
  };
  return lines.map(line => el('div', { className: 'moment' + (source ? ' two' : '') },
    source && el('div', { lang: source === 'English' ? 'en' : '' }, el('div', { className: 'sub' }, `${source === 'English' ? 'English' : 'Built-in'} ${tenths(line.at)}`), words(line.text, line.png, 'Built-in', '')),
    el('div', { lang: 'zh-Hant' }, el('div', { className: 'sub' }, line.chinese_at === null ? 'Chinese' : `Chinese ${tenths(line.chinese_at)} `,
      source && line.chinese_at !== null && (line.off === null ? 'already on screen' : apart(line.off))), words(line.chinese, line.chinese_png, 'Chinese', 'Nothing at this moment'))));
}

function drawUpload(title) {
  const send = async ([file]) => {
    if (!file) return;
    if (file.size > BIGGEST) { say('That file is too big for a subtitle'); return; }
    say('Uploading…');
    try {
      await call(`api/upload?title=${title.id}&name=${encodeURIComponent(file.name)}`, file);
      say('Checking your file against the video');
    } catch (error) { say(error.message); }
    refresh(true);
  };
  return [el('h3', {}, 'Found one yourself?'), dropBox('Drop a subtitle here, or click to choose one', 'srt, ass, sup, zip, rar or 7z', send),
    (title.hd.links || []).length > 0 && el('p', { className: 'sub', style: 'margin-top:16px' }, `On SubHD (${title.hd.about}): `, title.hd.links.map((link, n) => [n > 0 && ', ', site(link.label, link.address, { key: link.address, title: link.title })])),
    title.offers.length > 0 && el('p', { className: 'sub', style: 'margin-top:16px' }, 'Your browser can download these from r3sub: ',
      title.offers.map((offer, n) => [n > 0 && ', ', offerLink(offer, offer.about)])),
    el('p', { className: 'sub', style: 'margin-top:16px' }, 'Search by hand on ', search('r3sub', title), ', ', search('SubHD', title), ' or ', search('Zimuku', title))];
}

// --- which Chinese is this? -------------------------------------------------------------------
function drawLabel(data, path) {
  const { tracks, question } = data, look = labelled[path], taiwan = question === 'taiwan', given = look.answers, home = () => { location.hash = back.hash; };
  if (!tracks.length) return [film(data), el('p', {}, 'Nothing to check here any more.')];
  const ready = () => (taiwan ? 'one' in given : tracks.every(track => given[track.nth]));
  const save = el('button', {
    type: 'button', className: 'main', disabled: !ready(), key: 'savelabel', onclick: does(async () => {
      await call('api/label', { path, answers: taiwan ? Object.fromEntries(tracks.map(track => [track.nth, track.nth === given.one ? 'traditional' : 'cantonese'])) : given });
      delete labelled[path];
      home();
      return 'Saved';
    }),
  }, data.fix ? `Save and label the track${tracks.length > 1 ? 's' : ''}` : 'Save');
  const choice = (name, value, ...content) => el('label', { className: 'line top' }, el('input', {
    type: 'radio', name: 'track' + name, checked: given[name] === value, key: `track${name}-${value}`, onchange: () => { given[name] = value; save.disabled = !ready(); },
  }), el('div', { className: 'grow' }, content));
  const lines = track => (track.samples.length ? el('div', { className: 'shots' }, track.samples.map(sample => el('span', { className: 'shot', lang: 'zh-Hant' },
    sample.png ? el('img', { src: 'data:image/png;base64,' + sample.png, alt: 'Subtitle at ' + clock(sample.at) }) : sample.text)))
    : sub('No lines could be read from this track. Play the video to see what it is.'));
  const name = track => `Track ${track.number}` + (track.title ? ` (${track.title})` : '');
  const { compare } = data;
  if (look.up) { look.up = false; setTimeout(() => scrollTo(0, 0)); }
  const go = turn => does(async () => { look.turn = turn; look.up = true; });
  if (compare) {
    const same = !compare.moments.length && compare.next === null && !look.turn;
    return [
      film(data), el('h3', { style: 'margin-top:0' }, 'Which one is Taiwanese?'),
      sub(`${tracks.length} Traditional tracks. The other ones are labelled as Hong Kong`), el('p', {}, '\u00a0'),
      same ? el('div', { className: 'card' }, 'These tracks show exactly the same, so it makes no difference which one you choose.')
        : el('div', { className: 'card' }, sub(['Only lines that differ', compare.done > 0 && `${compare.done}% of the film compared`]),
          drawSides(compare.moments, tracks),
          el('div', { className: 'buttons' }, compare.next === null ? button('Start again', go(0), { key: 'others' }) : button('Show other lines', go(compare.next), { key: 'others' }),
            compare.next === null && sub('That was the end of the film.'))),
      el('div', { className: 'rows gap' }, tracks.map(track => choice('one', track.nth, name(track))), choice('one', null, 'None of them', sub('All of them are labelled as Hong Kong'))),
      el('div', { className: 'buttons' }, save, button('Not now', home)),
    ];
  }
  return [
    film(data), el('h3', { style: 'margin-top:0' }, taiwan ? 'Which one is Taiwanese?' : 'Which Chinese is this?'),
    sub(taiwan && `${tracks.length} Traditional tracks. The other ones are labelled as Hong Kong`), el('p', {}, '\u00a0'),
    taiwan ? el('div', { className: 'rows' }, tracks.map(track => choice('one', track.nth, name(track), lines(track))),
      choice('one', null, 'None of them', sub('All of them are labelled as Hong Kong')))
      : tracks.map(track => el('div', { className: 'card' }, el('div', {}, name(track)), lines(track),
        choice(track.nth, 'traditional', 'Traditional Chinese'), choice(track.nth, 'simplified', 'Simplified Chinese'),
        choice(track.nth, 'cantonese', 'Hong Kong or Cantonese'), choice(track.nth, 'other', "Something else, or I can't tell"))),
    el('div', { className: 'buttons' }, save, button('Show other lines', does(async () => { look.turn += 1; })), button('Not now', home)),
  ];
}

function drawSides(moments, tracks) {  // the same moment in every track
  if (!moments.length) return el('p', { className: 'sub' }, 'No difference in this part.');
  const shot = (png, alt) => el('span', { className: 'shot' }, el('img', { src: 'data:image/png;base64,' + png, alt,
    onload: event => { event.target.style.width = event.target.naturalWidth * 0.42 + 'px'; } }));  // the same size of letters everywhere
  return moments.map(moment => el('div', { className: 'moment side' },
    el('div', { className: 'whole' }, el('div', { className: 'sub' }, clock(moment.at)), moment.english_png ? shot(moment.english_png, 'English subtitle, as a picture') : moment.english && el('p', { lang: 'en' }, moment.english)),
    tracks.map((track, n) => el('div', { lang: 'zh-Hant' }, el('div', { className: 'sub' }, `Track ${track.number}`),
      moment.lines[n] ? shot(moment.lines[n], `Track ${track.number}, as a picture`) : el('p', { className: 'sub' }, 'Nothing at this moment')))));
}

// --- tools ------------------------------------------------------------------------------------
const toolTabs = now => tabs([['Fix sub timing', '#/tools'], ['Trim file tracks', '#/trimming'], ['Set sub delay', '#/delay']], now);

// The search in a tool. The field stays the same element, so that typing isn't disturbed when the page is drawn again.
function searchField(key, label, placeholder) {
  const field = el('input', { type: 'search', className: 'find', placeholder, 'aria-label': label, autocomplete: 'off', spellcheck: false, key,
    oninput: () => { clearTimeout(typing); typing = setTimeout(() => refresh(true), 200); } });
  const box = el('label', { className: 'seek' }, field);
  box.insertAdjacentHTML('afterbegin', '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.7 12.7 17 17"/></svg>');
  return { box, words: () => field.value.trim(), clear: () => { field.value = ''; } };
}
function toolSearch(key, label) {
  const { box, words } = searchField(key, label, 'Search your library'), results = el('div', { className: 'titles results' }), area = el('div', { className: 'rows search' }, box, results);
  return { words, show: nodes => { fill(results, [nodes || []]); return hold(area); } };
}
const checkSearch = toolSearch('checksearch', 'Search a movie or show to check'), trimSearch = toolSearch('trimsearch', 'Search a movie or show to trim'), delaySearch = toolSearch('delaysearch', 'Search a movie or show to set the delay for');

// What a tool is doing. The box is always there and always as high, so that nothing below it moves.
const progressBox = job => [el('h3', {}, 'Progress'), el('div', { className: 'rows' }, jobBlock(job))];
const some = (list, more) => [list, more > 0 && el('div', { className: 'line' }, sub(`and ${more} more. Type more of the name`))];
const chevron = () => el('i', { className: 'tip' });
const foldable = (key, title, side, inside) => el('details', { className: 'past', open: opened.has(key), 'data-title': title.id, ontoggle: event => { if (event.target.open === opened.has(key)) return; if (event.target.open) opened.add(key); else opened.delete(key); refresh(true); } },
  el('summary', { key: 'row' + key }, el('div', { className: 't' }, title.name, title.about && [' ', el('span', { className: 'kind' }, title.about)]), el('div', {}, side), chevron()), opened.has(key) && el('div', { className: 'in' }, inside()));

// --- the timing of what is there --------------------------------------------------------------
const CHECKING = ['Read', 'Compare', 'Listen', 'Completed'], CHECK_STAGES = ['read', 'compare', 'listen'];
const checkWords = now => (now.state === 'done' ? 'Checked' : now.paused ? 'Reading videos is paused' : now.stage === 'listen' ? `Listening to the voices, ${Math.round(now.percent)}%` : now.stage === 'compare' ? 'Comparing with the English in the video' : 'Reading the subtitles');

function checkJob(now) {
  const stop = () => button('Stop', does(async () => { await call('api/timing/stop', {}); return 'Stopped. What was found so far stays'; }), { key: 'stopcheck', className: 'same' });
  return { names: CHECKING, at: now.state === 'done' ? 4 : Math.max(0, CHECK_STAGES.indexOf(now.stage)), percent: now.percent, act: now.state !== 'done' && stop(),
    ...(now.whole ? { name: `Whole library, ${Math.min(now.done + 1, now.total)} of ${now.total}`, about: `Now: ${now.name}` } : { name: now.name, about: checkWords(now) + (now.left > 0 ? ` · ${now.left} more after this` : '') }) };
}

function drawTiming(data) {
  const { now, library, rows: wrong } = data;
  const fix = one => (one.state === 'fixed' ? button('Undo', does(async () => { await call('api/timing/undo', { path: one.path }); return 'The old timing is back'; }), { key: 'undofix' + one.path, className: 'same', 'aria-label': `Undo: ${one.name}` })
    : button('Fix', does(async () => { await call('api/timing/fix', { path: one.path }); return 'Fixed. You can undo it here or in History'; }), { key: 'fix' + one.path, className: 'same', 'aria-label': `Fix: ${one.name}` }));
  const check = (given, key, name) => button(key.startsWith('all') ? 'Check all' : 'Check', does(() => call('api/timing/check', given)), { key: 'check' + key, className: 'same', title: 'What is clearly off is corrected right away', 'aria-label': `Check ${name}` });
  const tone = { off: 'am', fixed: 'gr', ok: 'gr' }, fixable = ['off', 'slight', 'fixed'], busy = ['now', 'waiting'];
  const status = (one, words) => el('div', { className: 'sub ' + (tone[one.state] || '') }, words);

  function film(title) {
    const one = title.videos.find(video => video.file) || title.videos[0];
    const words = !one.file ? (one.inside ? 'The Chinese is inside the video' : 'No Chinese yet') : one.state === 'now' ? 'Checking' : one.state === 'waiting' ? 'Waiting' : one.state === 'ok' ? 'In sync' : one.words || 'Not checked';
    return el('div', { className: 'pair', 'data-title': title.id }, el('div', { className: 'grow' }, title.name, ' ', el('span', { className: 'kind' }, title.version), status(one, words)),
      one.file && (fixable.includes(one.state) ? fix(one) : busy.includes(one.state) ? null : check({ path: one.path }, one.path, title.name)));
  }
  function season(title) {
    const files = title.videos.filter(video => video.file), count = state => files.filter(video => state.includes(video.state)).length, off = count(['off']), good = count(['ok', 'slight', 'fixed']), left = title.videos.length - files.length;
    const side = count(['now']) ? tag('Checking', 'blue') : off ? tag(`${off} off`, 'warn') : files.length && good === files.length ? tag('In sync', 'ok') : good ? tag(`${good} of ${files.length} checked`) : tag(files.length ? 'Not checked' : 'No files');
    const about = amount(title.videos.length, 'episode') + (left ? `, ${left} without a Chinese file` : '');
    const look = { off: 'warn', ok: 'ok', slight: 'ok', fixed: 'ok', now: 'blue', waiting: 'soon' };
    return foldable('season' + title.id, { ...title, about }, side, () => [
      el('div', { className: 'eps' }, title.videos.map(one => el('button', { type: 'button', key: 'ep' + one.path, className: look[one.state] || '', disabled: !one.file || busy.includes(one.state), title: one.file ? 'Check this episode, and correct it if it is clearly off' : 'Has no Chinese file', onclick: does(() => call('api/timing/check', { path: one.path })) },
        one.short, el('span', { className: 'hide' }, { off: ' off', ok: ' in sync', slight: ' in sync', fixed: ' fixed', now: ' checking', waiting: ' waiting' }[one.state] || '')))),
      el('div', { className: 'keys' }, el('div', { className: 'key' }, [['ok', 'In sync'], ['warn', 'Off'], ['accent', 'Checking']].map(([colour, words]) => el('span', {}, el('i', { style: `background:var(--${colour})` }), words))), files.length > 0 && check({ title: title.id }, 'all' + title.id, title.name)),
      files.filter(one => one.words).map(one => el('div', { className: 'pair thin' }, el('div', { className: 'grow' }, one.short, el('span', { className: 'sub ' + (tone[one.state] || '') }, one.words)), fixable.includes(one.state) && fix(one)))]);
  }
  const words = checkSearch.words(), listed = words && (data.titles.length ? some(data.titles.map(title => (title.film ? film(title) : season(title))), data.more) : el('div', { className: 'pair' }, sub('Nothing in your library with that name.')));
  const ran = library.at ? `Last checked ${numbers(new Date(library.at * 1000))}` : 'Not checked yet', left = wrong.filter(one => one.state === 'off').length;
  return [toolTabs('#/tools'), columns(
    part('left', progressBox(now ? checkJob(now) : { name: 'Nothing running', about: 'Pick a title or check the whole library', names: CHECKING })),
    part('right', el('h3', {}, 'Check a movie or show'), checkSearch.show(listed)),
    part('below', el('h3', {}, 'Whole library'), el('div', { className: 'rows' },
      el('div', { className: 'pair' }, el('div', { className: 'grow' }, library.running ? 'Checking now' : library.done && library.done < library.total ? `Stopped after ${library.done} of ${library.total}` : ran), button('Check all', does(() => call('api/timing/check', {})), { key: 'checklibrary', className: 'same', disabled: library.running, 'aria-label': 'Check the whole library' })),
      wrong.length > 0 && [el('div', { className: 'lab' }, el('span', {}, 'Out of sync', el('b', {}, String(left))), left > 1 && button('Fix all', does(async () => { const { videos } = await call('api/timing/fixall', {}); return `Fixing ${amount(videos, 'subtitle')}. You can undo each one`; }), { key: 'fixall', className: 'small' })),
        wrong.map(one => el('div', { className: 'pair' }, el('div', { className: 'grow' }, one.name, status(one, one.words)), fix(one)))])))];
}

function moveCheck({ now }) {  // only the percentage changed, so everything else stays as it is
  const node = now && now.state !== 'done' && page.querySelector('.now'), line = node && node.querySelector('.steps .doing');
  if (line) line.style.setProperty('--part', `${now.percent || 1}%`);
  if (node && !now.whole && !now.left) node.querySelector('.about').textContent = checkWords(now);
}

// --- a delay by hand --------------------------------------------------------------------------
let moving = null;  // the video that was picked, and how much later its subtitle has to be shown
const delayWords = shift => (Math.abs(shift) < 0.05 ? ['0.0 s', ''] : [`${Math.abs(shift).toFixed(1)} s`, shift > 0 ? 'later' : 'earlier']);

function drawDelay(data) {
  const pick = one => () => { moving = moving && moving.path === one.path ? null : { path: one.path, name: one.name, shift: 0 }; refresh(true); };
  const step = by => button(`${by > 0 ? '+' : '\u2212'}${Math.abs(by)}`, () => { moving.shift = Math.max(-600, Math.min(600, Math.round((moving.shift + by) * 10) / 10)); refresh(true); }, { key: 'by' + by, 'aria-label': `${Math.abs(by)} s ${by > 0 ? 'later' : 'earlier'}` });
  const editor = () => {
    const [size, way] = delayWords(moving.shift);
    return el('div', { className: 'mover' }, el('div', { className: 'name' }, moving.name), sub('Chinese subtitle'), el('div', { className: 'size', role: 'status' }, size, way && el('small', {}, way)),
      el('div', { className: 'ends' }, el('span', {}, 'Earlier'), el('span', {}, 'Later')), el('div', { className: 'four' }, step(-1), step(-0.1), step(0.1), step(1)),
      el('div', { className: 'both' }, button('Cancel', () => { moving = null; refresh(true); }, { key: 'delaycancel' }), button('Save', does(async () => {
        const { path, shift } = moving;
        await call('api/delay', { path, shift });
        moving = null;
        return 'Saved. You can undo it here or in History';
      }), { key: 'delaysave', className: 'main', disabled: !way })));
  };
  const here = videos => !wide.matches && moving && videos.some(video => video.path === moving.path) && editor();  // in a narrow window right below what was picked
  const film = title => {
    const one = title.videos.find(video => video.file) || title.videos[0];
    return [el('div', { className: 'pair' }, el('div', { className: 'grow' }, title.name, ' ', el('span', { className: 'kind' }, title.version), !one.file && sub(one.inside ? 'The Chinese is inside the video' : 'No Chinese yet')),
      one.file && button(moving && moving.path === one.path ? 'Picked' : 'Pick', pick(one), { key: 'pick' + one.path, className: moving && moving.path === one.path ? 'same pick' : 'same', 'aria-label': `Pick ${title.name}` })), here(title.videos)];
  };
  const season = title => foldable('delay' + title.id, { ...title, about: amount(title.videos.length, 'episode') }, '', () => [el('div', { className: 'eps' }, title.videos.map(one => el('button', { type: 'button', key: 'move' + one.path, className: moving && moving.path === one.path ? 'pick' : '',
    disabled: !one.file, title: one.file ? '' : 'Has no Chinese file', onclick: pick(one) }, one.short))), here(title.videos)]);
  const words = delaySearch.words(), listed = words && (data.titles.length ? some(data.titles.map(title => (title.film ? film(title) : season(title))), data.more) : el('div', { className: 'pair' }, sub('Nothing in your library with that name.')));
  return [toolTabs('#/delay'), columns(
    wide.matches && part('left', el('h3', {}, 'Delay'), el('div', { className: 'rows' }, moving ? editor() : el('div', { className: 'now' }, el('div', { className: 'name idle' }, 'Nothing picked'), sub('Search a title and pick an episode')))),
    part('right', el('h3', {}, 'Pick a movie or show'), delaySearch.show(listed)),
    data.delays.length > 0 && part('below', el('h3', {}, 'Saved'), el('div', { className: 'rows' }, data.delays.map(one => el('div', { className: 'pair' }, el('div', { className: 'grow' }, one.name, sub(delayWords(one.shift).join(' '))),
      button('Undo', does(async () => { await call('api/delay/undo', { path: one.path }); return 'The old timing is back'; }), { key: 'undodelay' + one.path, className: 'same', 'aria-label': `Undo: ${one.name}` }))))))];
}

// --- trimming ---------------------------------------------------------------------------------
const ticks = {}, asking = new Set();  // what the user changed in the lists but didn't start yet
function drawTrimming(data) {
  const { titles, found, options, origins, trims } = data, run = trims.find(one => one.state === 'run') || trims.find(one => one.state === 'done'), told = opened.has('trimhelp');
  return [toolTabs('#/trimming'), columns(
    part('left', progressBox(run ? trimJob(run) : { name: 'Nothing running', about: 'Pick a title', names: TRIMMING }), drawPlanned(trims), wide.matches && drawFinished(data.finished)),
    part('right', el('div', { className: 'head' }, el('h3', {}, 'Trim a movie or show'), el('button', { type: 'button', className: told ? 'info on' : 'info', key: 'trimhelp', 'aria-label': 'What this does', 'aria-expanded': String(told), onclick: () => { if (!opened.delete('trimhelp')) opened.add('trimhelp'); refresh(true); } }, 'i')),
      told && el('div', { className: 'tell' }, el('p', {}, "Takes out sound and subtitles you don't need. The original sound, English and Traditional Chinese stay, unless you change that for a title."),
        !origins && el('p', {}, "Sonarr and Radarr aren't connected yet, so the app doesn't know the original languages and leaves all sound alone. You can connect them in Settings.")),
      trimSearch.show(trimSearch.words() && (found.length ? some(found.map(title => drawTrim(title, options, 'find')), data.more) : el('div', { className: 'pair' }, sub('No .mkv in your library with that name.')))),
      !wide.matches && drawFinished(data.finished),
      el('h3', {}, 'Whole library'), el('div', { className: 'rows titles' }, el('div', { className: 'pair' }, el('div', { className: 'grow' }, titles.length ? `${amount(titles.length, 'title')} with tracks to remove` : 'Nothing to remove')), titles.map(title => drawTrim(title, options, 'trim')))))];
}

function drawTrim(title, options, where) {
  const changes = ticks[title.id] || {}, all = title.tracks || [], { plan } = title, off = track => (track.key in changes ? changes[track.key] : track.off) && !track.fixed;
  const gone = all.filter(off), left = all.filter(track => track.kind === 'sound' && !off(track)), beside = title.external || [], adds = beside.filter(one => changes[`add ${one.key}`]);
  const changed = adds.length > 0 || all.some(track => off(track) !== track.off), sum = reckon(title, gone.map(track => track.key), adds.map(one => one.key)), work = trimWork(adds.length, sum.most, sum.even);
  const count = plan ? plan.count + plan.add : sum.most + adds.length, even = plan ? plan.even : sum.even;
  const set = change => { ticks[title.id] = change; asking.delete(title.id); refresh(true); };
  const line = track => {
    const last = track.kind === 'sound' && left.length === 1 && left[0] === track, name = track.kind === 'sound' ? track.name : [track.name, track.more].filter(Boolean).join(' ');
    const about = [track.kind === 'sound' && track.more, track.fixed || last && 'the last sound'].filter(Boolean).join(' · ');
    return el('label', { className: 'track' }, el('span', {}, name, about && el('small', {}, about)),
      el('input', { type: 'checkbox', checked: !off(track), disabled: Boolean(plan || track.fixed || last), key: `tick${where}${title.id}${track.key}`, 'aria-label': `Keep ${name}`, onchange: event => set({ ...changes, [track.key]: !event.target.checked }) }));
  };
  // an English file that goes inside takes the place of the track with sound descriptions
  const sdh = 'subtitle: English (SDH)', add = (one, on) => { const { [sdh]: _, ...rest } = changes; set({ ...(one.key === 'en' ? rest : changes), [`add ${one.key}`]: on, ...(one.key === 'en' && on && all.some(track => track.key === sdh) ? { [sdh]: true } : {}) }); };
  const outside = one => el('label', { className: 'track', title: 'A file next to the video. Tick it to put it into the video as well' }, el('span', {}, one.name, tag('External')),
    el('input', { type: 'checkbox', checked: Boolean(changes[`add ${one.key}`]), disabled: Boolean(plan), key: `tick${where}${title.id}add${one.key}`, 'aria-label': `Put ${one.name} into the video`, onchange: event => add(one, event.target.checked) }));
  const heading = (name, first) => el('div', { className: 'track top' }, el('span', {}, name), first && el('span', {}, 'Keep'));
  // subtitles that are left out unless the user wants them are only listed when asked for
  const sounds = all.filter(track => track.kind === 'sound'), stay = all.filter(track => track.kind === 'subtitle' && !track.off), others = all.filter(track => track.kind === 'subtitle' && track.off);
  const kept = others.filter(track => !off(track)).length, unfold = `others${title.id}`, listed = opened.has(unfold);
  const rest = others.length > 0 && [el('div', { className: 'track rest' }, el('span', {}, kept === others.length ? `${others.length} other${kept === 1 ? '' : 's'} will be kept` : `${kept ? `${others.length - kept} of ${others.length}` : others.length} other${others.length === 1 ? '' : 's'} will be removed`),
    button(listed ? 'Hide' : 'Show', () => { if (!opened.delete(unfold)) opened.add(unfold); refresh(true); }, { className: 'plain', key: where + unfold, 'aria-label': `${listed ? 'Hide' : 'Show'} the other subtitles` })), listed && others.map(line)];
  const status = plan ? (plan.state === 'run' ? tag('Running', 'blue') : plan.state === 'done' ? tag('Trimmed', 'ok') : plan.state === 'stuck' ? tag('Not trimmed', 'bad') : tag(plan.timed ? `${dayOf(plan.time)} ${plan.time}` : 'Up next')) : title.first ? tag(`Plays ${title.first}`, 'warn') : count ? trackWords(count, even) : title.unsure ? 'Your choice' : 'Nothing';
  const start = (at, message) => does(async () => { await call('api/trim', { title: title.id, gone: gone.map(track => track.key), add: adds.map(one => one.key), at }); asking.delete(title.id); delete ticks[title.id]; return message; });
  const videos = title.film ? '' : amount(sum.videos, 'episode');
  let time = options.trim_at;
  const foot = () => (plan ? el('div', { className: 'foot' }, sub(plan.state === 'plan' ? `Planned: ${trimWork(plan.add, plan.count, plan.even).toLowerCase()}. Cancel to change the list` : plan.state === 'run' ? `Running: ${trimWork(plan.add, plan.count, plan.even).toLowerCase()}` : plan.state === 'stuck' ? large(plan.note) : 'Done'),
    plan.state === 'stuck' && startTrim(plan, 'Try again'), plan.state === 'plan' && plan.timed && [moveTrim(plan), startTrim(plan)], plan.state !== 'done' && cancelTrim(plan))
    : asking.has(title.id) && count ? el('div', { className: 'ask' }, el('p', {}, `${work} ${adds.length ? 'in' : 'from'} ${sum.videos > 1 ? 'each of ' : ''}${amount(sum.videos, 'video')}? It takes about ${title.minutes} min and can't be undone.`),
      el('div', { className: 'plan' }, button('Back', () => { asking.delete(title.id); refresh(true); }, { key: 'askback' }), button('Start now', start('', 'It starts as soon as nothing else is being trimmed'), { key: 'asknow' }),
        el('span', { className: 'later' }, timePicker(time, 'askat', async at => { time = at; await call('api/settings', { trim_at: at }); }), button('Schedule', event => start(time, `Planned: ${dayOf(time).toLowerCase()} at ${time}`)(event), { className: 'main', key: 'asklater' }))))
      : el('div', { className: 'foot' }, sub(!count ? 'Nothing will be removed' : [videos, `about ${title.minutes} min`].filter(Boolean).join(', ')),
        changed && button('Back to suggested', () => set({}), { className: 'plain', key: `suggested${where}${title.id}` }),
        title.first && button(`Only make ${title.next} the default`, does(async () => { await call('api/trim/first', { title: title.id }); return `${title.next} plays first now`; }), { key: `first${where}${title.id}` }),
        button(count ? work : 'Remove', () => { asking.add(title.id); refresh(true); }, { disabled: !count, key: `remove${where}${title.id}` })));
  return foldable(where + title.id, { ...title, about: title.version }, status, () => title.tracks && [el('div', { className: 'halves' }, sounds.length > 0 && el('div', {}, heading('Sound', true), sounds.map(line)), beside.length + stay.length + others.length > 0 && el('div', {}, heading('Subtitles', stay.length + others.length > 0 && (!sounds.length || wide.matches || beside.length > 0)), beside.map(outside), stay.map(line), rest)), foot()]);
}

// --- history ----------------------------------------------------------------------------------
const AI_STATES = {
  connected: ['Connected', 'ok'], checking: ['Checking', ''], off: ['Not used', ''], 'needs a model': ['Needs a model', 'warn'], 'not reachable': ['Not reachable', 'bad'],
  'key refused': ['Key refused', 'bad'], 'unknown model': ['Unknown address or model', 'bad'], "can't read pictures": ["Can't read pictures", 'bad'],
};

const historySearch = searchField('historysearch', 'Search changes', 'Search changes');
const KINDS = { all: 'All changes', added: 'Added', timing: 'Timing', trimmed: 'Trimmed', other: 'Other' }, KIND_OF = { added: 'added', 'built in': 'added', timing: 'timing', delay: 'timing', trimmed: 'trimmed' };
let kindShown = 'all';
function allChanges() { kindShown = 'all'; historySearch.clear(); }
const historyTabs = now => tabs([['Changes', '#/history'], ['Uploaded subtitles', '#/uploads']], now);

function drawHistory(data) {
  const by = entry => (entry.who === 'you' ? 'chosen by you' : entry.who === 'the words' ? 'by its words' : 'read by ' + entry.who);
  const change = track => `Track ${track.number}: ${track.old ? `"${track.old}" → ` : ''}"${track.new}"`;
  const open = data.labels.filter(entry => ['waiting', 'failed'].includes(entry.state));
  const waiting = [
    ...open.map(entry => {
      const failed = entry.state === 'failed';
      return row(entry.name, '', [...entry.tracks.map(change), by(entry), failed ? entry.note
        : entry.note === 'torrent' ? "Its torrent is still active, so the label is changed once that's gone" : 'Changed in a few minutes'],
      tag(failed ? 'Problem' : 'Waiting', failed ? 'bad' : 'warn'), failed && button('Try again', does(() => call('api/retry', { path: entry.path })), { key: 'retry' + entry.id }));
    }),
    ...data.reading.map(name => row(name, '', [`Has a Chinese track without a clear label. The AI can't look at it now (${(AI_STATES[data.ai] || [data.ai])[0].toLowerCase()}), so it is tried again later`], tag('Waiting', 'warn'))),
  ];
  // one block for what was done to a title on one day
  const blocks = new Map(), put = (entry, kind, words, undo) => {
    const key = `${day(entry.at)} ${entry.title || entry.heading} ${kind}`, block = blocks.get(key);
    if (block) block.list.push({ ...entry, words, undo });
    else blocks.set(key, { key, kind, at: entry.at, title: entry.title, name: entry.heading, list: [{ ...entry, words, undo }] });
  };
  const source = text => {  // the name of a file is no news, but where it came from is
    const file = /^.+\.(?:srt|ass|ssa|sup|zip|rar|7z)(?:, (.*))?$/i.exec(text);
    return file ? ['Your file', ...(file[1] || '').split(', ')].filter(Boolean) : text.split(', ');
  };
  const undo = (path, given, message) => does(async () => { await call(path, given); return message; });
  const newest = new Set();  // one that was replaced later comes back when the later one is undone
  for (const entry of data.added.filter(one => ['done', 'old'].includes(one.state))) {
    const clean = entry.source.startsWith('cleaned up'), timing = entry.source.startsWith('timing fixed'), delay = entry.source.startsWith('delay set');
    if (newest.has(entry.path)) continue;
    newest.add(entry.path);
    put(entry, clean ? 'clean' : timing ? 'timing' : delay ? 'delay' : 'added', timing ? [large(entry.source.slice(14))] : delay ? [entry.source.slice(11)] : clean ? [large(entry.source.replace(/^cleaned up:? ?/, '')) || 'Marks left out'] : source(entry.source), entry.state === 'done' && undo('api/remove', { path: entry.path, placed: entry.id }, 'Taken back. What was there before is in place again'));
  }
  for (const entry of data.labels.filter(one => one.state === 'done')) put(entry, 'label', [...entry.tracks.map(change), by(entry)], undo('api/undo', { path: entry.path, label: entry.id }, 'The old label is back'));
  for (const event of data.events.filter(one => SAVED.test(one.text))) put(event, 'built in', [event.text.split(' · ')[0]]);
  const TRIMMED = /^Trimmed · (?:\d+ tracks? removed: (.*?))?(?:(?:; )?added: (.*))?$/;
  for (const event of data.events.filter(one => TRIMMED.test(one.text))) put(event, 'trimmed', (([, gone, added]) => [gone && `Without ${gone}`, added && `${added.replace(', ', ' and ')} put into the video`].filter(Boolean))(TRIMMED.exec(event.text)));
  const wanted = historySearch.words().toLowerCase().split(/\s+/).filter(Boolean), narrowed = wanted.length > 0 || kindShown !== 'all';
  const fits = block => (kindShown === 'all' || (KIND_OF[block.kind] || 'other') === kindShown) && wanted.every(word => [block.name, ...block.list.flatMap(one => [one.name, one.episode, ...one.words])].join(' ').toLowerCase().includes(word));
  const list = [...blocks.values()].filter(fits).sort((a, b) => b.at - a.at), few = 40, shown = opened.has('allhistory') ? list : list.slice(0, few), days = new Map();
  for (const block of shown) days.set(day(block.at), [...(days.get(day(block.at)) || []), block]);
  const time = at => new Date(at * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  const drawBlock = ({ key, kind, at, title, name, list: parts }) => {
    const many = parts.length > 1, same = parts[0].words.filter(word => parts.every(one => one.words.includes(word))), sorted = [...parts].sort((a, b) => (a.episode || a.name || '').localeCompare(b.episode || b.name || ''));
    const back = (one, n) => one.undo && button('Undo', one.undo, { className: 'small', key: `undo${key}${n}`, 'aria-label': `Undo ${one.episode || name}` });
    const look = kind === 'clean' ? tag('Cleaned up', 'blue') : kind === 'timing' ? tag('Timing fixed', 'blue') : kind === 'delay' ? tag('Delay set', 'blue') : kind === 'trimmed' ? tag('Trimmed', 'blue') : kind === 'label' ? tag('Label corrected') : tag(many ? `${parts.length} added` : 'Added', 'ok');
    const undos = () => el('div', { className: 'undos' }, sorted.map((one, n) => el('div', { title: one.source || '' }, el('span', {}, one.episode || one.name), back(one, n)))), fold = { 'data-title': title || '', open: opened.has(key), ontoggle: event => { if (event.target.open) opened.add(key); else opened.delete(key); } };
    if (wide.matches) {
      const cells = [el('time', {}, time(at)), el('span', { className: 't' }, name), el('span', { className: 'dim' }, many ? (parts[0].episode ? amount(parts.length, 'episode') : `${parts.length} times`) : parts[0].episode), el('span', { className: 'dim' }, large(same.join(', ')) || (parts[0].episode ? 'Not the same for every episode' : '')), look];
      return many ? el('details', { className: 'past', ...fold }, el('summary', { key: 'past' + key }, cells, chevron()), el('div', { className: 'in' }, undos())) : el('div', { className: 'did', 'data-title': title || '' }, cells, back(parts[0], 0) || el('span'));
    }
    return el('details', { className: 'past', ...fold },
      el('summary', { key: 'past' + key }, el('time', {}, time(at)), el('span', { className: 't' }, name + (!many && parts[0].episode ? ` · ${parts[0].episode}` : '')), look, chevron()),
      el('div', { className: 'in' }, sub(same), many ? undos() : back(parts[0], 0)));
  };
  return [historyTabs('#/history'), el('div', { className: 'with' }, hold(historySearch.box), el('select', { className: 'clock', key: 'kind', 'aria-label': 'Which changes', onchange: event => { kindShown = event.target.value; event.target.blur(); refresh(true); } },
    Object.entries(KINDS).map(([value, text]) => el('option', { value, selected: value === kindShown }, text)))),
  !narrowed && waiting.length > 0 && [el('h3', {}, 'Waiting'), rows(waiting)], !list.length && rows([], narrowed ? 'No changes like that.' : 'Nothing yet.'),
    [...days].map(([name, some], n) => [el('h3', {}, name), el('div', { className: 'rows log' }, (n === 0 || wide.matches) && heads(...(wide.matches ? ['Time', 'Title', 'Episode', 'What was done', 'Status', ''] : ['Time', 'Title', 'Status', ''])), some.map(drawBlock))]),
    list.length > few && button(shown.length < list.length ? 'Show older' : 'Show fewer', () => { if (!opened.delete('allhistory')) opened.add('allhistory'); refresh(true); }, { className: 'plain', key: 'allhistory' })];
}

// --- what the user handed in -------------------------------------------------------------------
const uploadSearch = searchField('uploadsearch', 'Search uploaded subtitles', 'Search uploaded subtitles');
const bytes = size => (size < 100000 ? `${Math.max(1, Math.round(size / 1000))} KB` : `${(size / 1e6).toFixed(size < 9.95e6 ? 1 : 0)} MB`);
let order = 'at';

function drawUploads({ shows }) {
  const words = uploadSearch.words().toLowerCase(), list = shows.filter(show => show.name.toLowerCase().includes(words)).sort((a, b) => b[order] - a[order]), sum = name => list.reduce((all, show) => all + show[name], 0);
  const spell = numbers => {
    const real = numbers.filter(number => number > 0), run = real.length > 2 && real[real.length - 1] - real[0] === real.length - 1;
    return [real.length > 0 && `${real.length > 1 ? 'Seasons' : 'Season'} ${run ? `${real[0]} to ${real[real.length - 1]}` : real.join(', ')}`, numbers.includes(0) && 'specials'].filter(Boolean).join(', ');
  };
  const about = show => [spell(show.seasons), amount(show.files, 'file'), show.later.length > 0 && `${spell(show.later).toLowerCase()} not in your library yet`].filter(Boolean).join(', ');
  const remove = show => (asking.has(show.folder) ? el('span', { className: 'sure' }, button('Keep', () => { asking.delete(show.folder); refresh(true); }, { key: 'keep' + show.folder }), button('Delete', does(async () => {
    const { files } = await call('api/uploads/delete', { folder: show.folder });
    asking.delete(show.folder);
    return `${amount(files, 'file')} deleted`;
  }), { key: 'really' + show.folder, className: 'main', 'aria-label': `Really delete the files for ${show.name}` })) : button('Delete', () => { asking.add(show.folder); refresh(true); }, { key: 'delete' + show.folder, className: 'same', 'aria-label': `Delete the files for ${show.name}` }));
  return [historyTabs('#/uploads'), el('div', { className: 'with' }, hold(uploadSearch.box), el('select', { className: 'clock', key: 'order', 'aria-label': 'Order', onchange: event => { order = event.target.value; event.target.blur(); refresh(true); } },
    [['at', 'Newest first'], ['size', 'Largest first']].map(([value, text]) => el('option', { value, selected: value === order }, text)))),
  el('p', { className: 'sub intro' }, list.length ? `${amount(sum('files'), 'file')}, ${bytes(sum('size'))}. They are used again when a new episode or another version of a video arrives.` : ''),
  el('div', { className: 'rows stored' }, list.length > 0 && wide.matches && heads('Title', 'Content', 'Uploaded', 'Size', ''),
    list.length ? list.map(show => (wide.matches ? el('div', { className: 'did' }, el('span', { className: 't' }, show.name), el('span', { className: 'dim' }, about(show)), el('span', { className: 'dim' }, day(show.at)), el('span', { className: 'dim' }, bytes(show.size)), remove(show))
      : el('div', { className: 'pair' }, el('div', { className: 'grow' }, show.name, sub(about(show), day(show.at), bytes(show.size))), remove(show)))) : sub(words ? 'Nothing stored with that name.' : 'Subtitles that you hand in are kept here.'))];
}

// --- settings ---------------------------------------------------------------------------------
function drawSettings(data) {
  const { options } = data, change = given => call('api/settings', given).then(() => refresh(true), error => say(error.message));
  const setting = (name, details, field) => el('label', { className: 'line' }, el('div', { className: 'grow' }, name, sub(details)), field);
  const check = (name, checked, given) => el('input', { type: 'checkbox', checked, key: name, onchange: event => change(given(event.target.checked)) });
  const select = (name, value, choices, given) => el('select', { key: name, onchange: event => change(given(event.target.value)) },
    choices.map(([key, text]) => el('option', { value: key, selected: key === value }, text)));
  const links = el('div', {}, button('Show the link', async () => {
    try {
      const { link } = await call('api/links');
      links.replaceChildren(el('div', { className: 'field' }, el('input', { type: 'text', readOnly: true, value: link.startsWith('http') ? link : location.origin + link, 'aria-label': 'Link', onfocus: event => event.target.select() })));
    } catch (error) { say(error.message); }
  }));
  const app = (name, details, look, inside) => el('details', { className: 'past app', open: opened.has('app' + name), ontoggle: event => { if (event.target.open === opened.has('app' + name)) return; if (event.target.open) opened.add('app' + name); else opened.delete('app' + name); refresh(true); } },
    el('summary', { key: 'app' + name }, el('div', { className: 'grow' }, name, sub(details)), look, chevron()), opened.has('app' + name) && el('div', { className: 'in form' }, inside()));
  const { ai, jellyfin_about: jellyfin, plex_about: plex, solver, sonarr, radarr } = data;
  return [columns(
    part('half', el('h3', {}, 'Subtitles to keep'),
      el('div', { className: 'rows' },
        setting('Traditional Chinese', ['Never Simplified or Cantonese'], check('zh', options.keep.zh, on => ({ keep: { ...options.keep, zh: on } }))),
        setting('English', ["With sound descriptions only if there's nothing else"], check('en', options.keep.en, on => ({ keep: { ...options.keep, en: on } })))),
      el('h3', {}, 'New downloads'),
      el('div', { className: 'rows' },
        setting('Trim new videos', ['Right after the import, before the subtitle search. Keeps the original sound, English and Traditional Chinese'], check('trim_new', options.trim_new, on => ({ trim_new: on }))),
        setting('Save built-in subtitles after each import', [], check('save_new', options.save_new, on => ({ save_new: on }))),
        setting('Search online when Chinese is missing', ['New imports again after 1, 3, 7 and 14 days, and everything that is still missing once a month. Not what you skipped'], check('search_new', options.search_new, on => ({ search_new: on }))),
        setting('When something is found', [ai.state === 'off' && options.approve === 'ai' && 'No AI is connected yet, so the app asks you'],
          select('approve', options.approve, [['ai', 'Let the AI decide'], ['timing', 'Use it if timing matches'], ['me', 'Ask me first']], value => ({ approve: value }))),
        setting('Preferred type', [], select('prefer', options.prefer, [['sup', 'PGS, then SRT'], ['srt', 'SRT, then PGS']], value => ({ prefer: value })))),
      el('h3', {}, 'Where to search'),
      el('div', { className: 'rows' },
        setting('r3sub', ['Searched by the app, one page every 5 seconds. When r3sub only lets browsers download, you get a direct link to the best match'], check('r3sub', options.r3sub, on => ({ r3sub: on }))),
        setting('SubHD', ['Searched when r3sub has nothing good. The site only lets people download, so you get a link to the best match, and the app does the rest with the file'], check('subhd', options.subhd, on => ({ subhd: on }))),
        row('Zimuku', '', ["Doesn't let apps in at all, so you search and download there. The app does the rest with the file"], tag('By hand')))),
    part('half', el('h3', {}, 'Connected apps'),
      el('div', { className: 'rows' },
        app('AI', 'Checks that the words of a subtitle are right', tag(...(AI_STATES[ai.state] || [ai.state, 'bad'])), () => drawAI(ai)),
        app('Sonarr', 'Tells the original language of a show', serviceTag(sonarr), () => drawSonarr(sonarr, 'Sonarr')),
        app('Radarr', 'Tells the original language of a movie', serviceTag(radarr), () => drawSonarr(radarr, 'Radarr')),
        app('Plex', 'Shows new subtitles and trimmed videos right away', plexTag(plex), () => drawPlex(plex, data.counts.videos)),
        app('Jellyfin', 'Shows new subtitles and trimmed videos right away', playerTag(jellyfin), () => drawPlayer(jellyfin, data.counts.videos, 'Jellyfin')),
        app('FlareSolverr', "Gets past r3sub's browser check", tag(...(SOLVER_STATES[solver.state] || [solver.state, 'bad'])), () => drawSolver(solver)),
        app('Link for Sonarr and Radarr', 'Tells the app about a new video right away', null, () => [el('div', { className: 'line' }, el('div', { className: 'grow' },
          sub('Without this, new videos are found once a day at 05:20. Add the link under Settings, Connect, Webhook, with only "On File Import" and "On File Upgrade" ticked'), links))])),
      el('h3', {}, 'Library'),
      el('div', { className: 'rows' }, row('Look for new videos', '', ['Also done by itself every day at 05:20'], button('Look now', does(async () => { await call('api/scan', {}); return 'Looking'; }))),
        setting('Fix unclear Chinese labels in the video', ['Changes only the label, never picture, sound or subtitles. Files that a torrent still uses wait until it\'s gone'], check('fix', options.fix_labels, on => ({ fix_labels: on }))))))];
}

const PLAYER_STATES = { connected: ['Connected', 'ok'], 'no key': ['Not used', ''], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] };
const playerTag = player => tag(...(player.state === 'connected' && player.found === 0 ? ['No videos found', 'warn'] : player.state === 'no key' && player.address ? ['Without a key', 'warn'] : PLAYER_STATES[player.state] || [player.state, 'bad']));
const serviceStates = service => ({ connected: ['Connected', 'ok'], 'no key': service.address ? ['Without a key', 'warn'] : ['Not used', ''], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] });
const serviceTag = service => tag(...(serviceStates(service)[service.state] || [service.state, 'bad']));
const SOLVER_STATES = { connected: ['Connected', 'ok'], off: ['Not used', ''], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'], 'something else answers': ["That isn't FlareSolverr", 'bad'] };

// Jellyfin and Plex: an address, a key, and where they have the videos
const PLAYERS = {
  Jellyfin: { port: 8096, key: 'API key', where: 'Make one in Jellyfin under Dashboard, API Keys', path: 'Open its ⋮ menu and choose Media Info.' },
  Plex: { port: 32400, key: 'Token', where: 'In Plex Web, open any film, then ⋯, Get Info, View XML. The address of that page ends with X-Plex-Token=, and what follows is the token', path: 'Open its ⋯ menu and choose Get Info.' },
};
// Plex tells the app its address and a token once the user has allowed that on Plex's own page
const plexTag = plex => (plex.signing ? { waiting: tag('Waiting', 'blue'), looking: tag('Looking', 'blue'), choose: tag('Choose a server', 'warn'), failed: tag('Not connected', 'bad') }[plex.signing.state] : playerTag(plex));
async function signIn() {
  const page = window.open('', '_blank');  // right at the click, or the browser takes it for an advert
  if (page) page.opener = null;
  try {
    const { link } = await call('api/plex/signin', {});
    if (page) page.location.replace(link);
  } catch (error) { if (page) page.close(); say(error.message); }
  refresh(true);
}
function drawPlex(plex, videos) {
  const { signing } = plex, line = (text, details, ...buttons) => el('div', { className: 'line' }, el('div', { className: 'grow' }, text, details && sub(details)), buttons);
  const cancel = (text = 'Cancel') => button(text, does(async () => { await call('api/plex/cancel', {}); }), { key: 'plexcancel' }), start = text => button(text, signIn, { key: 'plexsign', className: 'main' });
  const has = found => (found ? `Has ${found} of ${amount(videos, 'video')}` : 'None of your videos');
  if (signing && signing.state === 'waiting') return [line('Allow the app on the page that opened', 'This goes on by itself as soon as you have', cancel()), el('p', { className: 'sub again' }, el('a', { href: signing.link, target: '_blank', rel: 'noopener noreferrer', key: 'plexagain' }, 'Open the page again'))];
  if (signing && signing.state === 'looking') return line('Looking for your videos', 'This can take a minute', cancel());
  if (signing && signing.state === 'choose') return [line('Which server plays these videos?', '', cancel()), signing.servers.map(one => line(one.name, one.there ? has(one.found) : "Can't be reached from here",
    one.there && button('Use', does(async () => { await call('api/plex/choose', { id: one.id }); return `${one.name} is connected`; }), { key: 'plexuse' + one.id, className: 'same', 'aria-label': `Use ${one.name}` })))];
  const byHand = el('details', { className: 'how byhand', open: opened.has('plexself'), ontoggle: event => { if (event.target.open === opened.has('plexself')) return; if (event.target.open) opened.add('plexself'); else opened.delete('plexself'); refresh(true); } },
    el('summary', { key: 'plexself' }, 'Enter it yourself'), opened.has('plexself') && el('div', { className: 'form' }, drawPlayer(plex, videos, 'Plex')));
  const leave = plex.key && button('Disconnect', does(async () => { await call('api/plex/leave', {}); return 'Plex is disconnected'; }), { key: 'plexleave' });
  if (signing) return [line(signing.why, '', cancel('Close'), start('Try again')), byHand];
  if (plex.state === 'connected') return [line(plex.name || plex.address, plex.found === null ? '' : has(plex.found) + (plex.example ? `, for example ${plex.example}` : ''), leave), byHand];
  if (plex.state === 'checking') return [line('Checking the connection', '', leave), byHand];
  return [line(plex.key ? 'Connect it again' : 'Connect your Plex account', "Plex's own page opens, and you allow the app there. The app never sees your password", leave, start('Sign in with Plex')), byHand];
}
const playerDrafts = {};  // what was typed but not saved yet
function drawPlayer(player, videos, name) {
  const small = name.toLowerCase(), told = PLAYERS[name], now = { address: player.address, key: '', folder: player.folder, ...playerDrafts[name] }, connected = player.state === 'connected';
  const field = (part, label, placeholder) => el('input', { type: part === 'key' ? 'password' : 'text', value: now[part], placeholder, autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: small + part, oninput: event => { playerDrafts[name] = { ...playerDrafts[name], [part]: event.target.value }; } });
  const line = (label, details, input, more) => el('div', { className: 'line wide' }, el('div', { className: 'grow' }, label, sub(details), more), input);
  const byHand = el('details', { className: 'how', open: opened.has(small + 'how'), ontoggle: event => { if (event.target.open) opened.add(small + 'how'); else opened.delete(small + 'how'); } },
    el('summary', { key: small + 'how' }, 'How to find it yourself'),
    el('ol', { className: 'sub' }, el('li', {}, `In ${name}, open any film that is on this server.`), el('li', {}, told.path),
      el('li', {}, 'Look at its path, for example ', el('code', {}, el('b', {}, '/data/media'), '/movies/Tenet (2020)/Tenet (2020).mkv')),
      el('li', {}, 'Copy only the part before /movies or /tv. Here that is ', el('code', {}, el('b', {}, '/data/media')))));
  const matched = connected && player.found !== null && (player.found ? sub(`${name} has ${player.found} of ${amount(videos, 'video')} there, for example ${player.example}`)
    : sub(player.folder ? `None of your videos is in that folder in ${name}. Empty the field and save, and the app looks for the right one` : `The app couldn't find your videos in ${name}. Does a library there have the same files?`));
  return [
    line('Address', [`After adding a subtitle or trimming a video, the app asks ${name} to look at that one video again, so it shows up without a library scan. A video that someone is watching isn't replaced, and planned trimming waits`], field('address', `Address of ${name}`, `http://…:${told.port}`)),
    line(told.key, [`${told.where}. It stays on the server and is never shown again`], field('key', `${name} ${told.key}`, player.key ? 'Saved' : `Paste the ${told.key.replace('T', 't')} here`)),
    line(`Media folder in ${name}`, [`The same video can have another path in ${name} than in this app. With the wrong folder, new subtitles are saved but ${name} is never told about them.`, 'Leave this empty, and the app finds it by comparing file names'].join(' '),
      field('folder', `Media folder in ${name}`, 'Empty: found by itself'), byHand),
    el('div', { className: 'line' }, el('div', { className: 'grow' }, matched),
      button('Save and test', does(async () => {
        const { state, found } = await call('api/' + small, { address: player.address, folder: player.folder, key: '', ...playerDrafts[name] });
        delete playerDrafts[name];
        return state !== 'connected' ? `Saved, but: ${(PLAYER_STATES[state] || [state])[0].toLowerCase()}` : found ? `${name} is connected, and your videos were found` : `${name} is connected, but your videos were not found there`;
      }), { key: 'save' + small }))];
}

const services = {};  // what was typed for Sonarr and Radarr but not saved yet
function drawSonarr(service, name) {
  const states = serviceStates(service);
  const now = { address: service.address, key: '', ...services[name] }, small = name.toLowerCase(), shows = name === 'Sonarr';
  const field = (part, label, placeholder) => el('input', { type: part === 'key' ? 'password' : 'text', value: now[part], placeholder, autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: small + part, oninput: event => { services[name] = { ...services[name], [part]: event.target.value }; } });
  return el('div', { className: 'line' }, el('div', { className: 'grow' },
    sub(`Tells the app which language a ${shows ? 'show' : 'movie'} was made in, so that trimming keeps the original sound.${shows ? ' Also opens the page of a show where another release has Chinese.' : ''} The key is under Settings, General in ${name}. Nothing is downloaded or changed by the app`),
    el('div', { className: 'field' }, field('address', `Address of ${name}`, `http://…:${shows ? 8989 : 7878}`), field('key', `${name} API key`, service.key ? 'Key: saved' : 'API key'), button('Save and test', does(async () => {
      const { state, shows: count } = await call('api/' + small, { address: service.address, key: '', ...services[name] });
      delete services[name];
      return state === 'connected' ? `${name} is connected, with ${amount(count, shows ? 'show' : 'movie')}` : state === 'no key' ? 'Saved' : `Saved, but: ${(states[state] || [state])[0].toLowerCase()}`;
    }), { key: 'save' + small }))));
}

function drawSolver(solver) {
  const states = SOLVER_STATES;
  return el('div', { className: 'line' }, el('div', { className: 'grow' }, sub('Gets past r3sub\'s browser check, so you don\'t have to download yourself. Use one on the same internet connection as this app. Leave empty to go without'),
    el('div', { className: 'field' }, el('input', { type: 'text', value: solverDraft === null ? solver.address : solverDraft, placeholder: 'http://…:8191', autocomplete: 'off', spellcheck: false, 'aria-label': 'Address of FlareSolverr', key: 'solver',
      oninput: event => { solverDraft = event.target.value; } }),
    button('Save and test', does(async () => {
      const { state } = await call('api/solver', { address: solverDraft === null ? solver.address : solverDraft });
      solverDraft = null;
      return { connected: 'FlareSolverr is connected', off: 'Saved. The app goes without FlareSolverr' }[state] || `Saved, but: ${(states[state] || [state])[0].toLowerCase()}`;
    }), { key: 'savesolver' }))));
}

function drawAI(ai) {
  const now = draft || { address: ai.address, model: ai.model, key: '' }, type = (name, value) => { draft = { ...now, ...draft, [name]: value }; };
  const field = (name, label, more) => el('input', { type: name === 'key' ? 'password' : 'text', value: now[name], autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: 'ai' + name, oninput: event => type(name, event.target.value), ...more });
  const line = (label, details, input) => el('label', { className: 'line wide' }, el('div', { className: 'grow' }, label, sub(details)), input);
  const listed = ai.models.length > 0 && now.address === ai.address;
  return [
    line('Address', ['Reads picture subtitles, and checks that a download says the same as the video. Any OpenAI-compatible API with a model that can see pictures. Only a few subtitle lines are sent there. Without it, the app asks you'],
      field('address', 'Address', { placeholder: 'http://…:8000/v1' })),
    line('Model', [], listed ? el('select', { key: 'aimodel', onchange: event => type('model', event.target.value) },
      [...new Set([now.model, ...ai.models])].filter(Boolean).map(name => el('option', { value: name, selected: name === now.model }, name)))
      : field('model', 'Model', { placeholder: 'Empty: the first one it has' })),
    line('Key', ["Leave empty if it doesn't need one"], field('key', 'Key', { placeholder: ai.key ? 'Saved' : 'None' })),
    el('div', { className: 'line' }, el('div', { className: 'grow' }, ai.state === 'connected' && ai.took > 0 && el('span', { className: 'sub' }, `It read a test picture in ${ai.took} s`)),
    button('Save and test', does(async () => {
      const { state } = await call('api/ai', { address: '', model: '', key: '', ...now, ...draft });
      draft = null;
      return { connected: 'The AI can read subtitles', off: 'Saved. The app asks you instead' }[state] || `Saved, but: ${(AI_STATES[state] || [state])[0].toLowerCase()}`;
    }), { key: 'saveai' }))];
}

addEventListener('hashchange', open);
document.addEventListener('visibilitychange', () => { if (!document.hidden && !views[route()[0]].once) refresh(); });
setInterval(keepUp, 2000);
keepUp();
open();
