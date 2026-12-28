'use strict';
// Asks the app how things are every few seconds, and draws the page again when something changed.
// Names and texts from websites and files are only ever added as text, never as HTML.
const page = document.querySelector('#page'), lost = document.querySelector('#lost'), note = document.querySelector('#note');
let shown = '', timer = 0, noteTimer = 0;
const opened = new Set(), picked = {}, looks = {}, labelled = {}, answers = new Map();
const BIGGEST = 200 * 1024 * 1024;
let draft = null, solverDraft = null, jellyfinDraft = null, sonarrDraft = null;  // what was typed in the settings but not saved yet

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
const amount = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`;
const two = number => String(Math.floor(number)).padStart(2, '0');
const clock = at => `${Math.floor(at / 3600)}:${two(at / 60 % 60)}:${two(at % 60)}`;
const tenths = at => { const all = Math.max(0, Math.round(at * 10)); return `${clock(Math.floor(all / 10))}.${all % 10}`; };

function when(at, exact) {
  const date = new Date(at * 1000), time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === new Date().toDateString()) return time;
  return date.toLocaleDateString([], { day: 'numeric', month: 'short' }) + (exact ? ' ' + time : '');
}
const site = (name, address, props) => el('a', { href: address, target: '_blank', rel: 'noopener', key: name, ...props }, name);
const SITES = {
  r3sub: title => 'https://r3sub.com/search.php?s=' + encodeURIComponent(title.imdb || title.search),
  SubHD: title => 'https://subhd.tv/search/' + encodeURIComponent(title.imdb || title.search),
  Zimuku: title => 'https://zimuku.org/search?q=' + encodeURIComponent(title.search),
};
const search = (name, title, props) => site(name, SITES[name](title), { key: name + title.id, 'aria-label': `Find ${title.name} on ${name}`, ...props });

// Which film this page is about. It stays in view while scrolling.
const film = data => el('div', { className: 'film' }, el('a', { className: 'button back', href: back.hash, key: 'back' }, `← ${NAMES[back.hash.replace(/^#\/?/, '')] || 'Need action'}`), el('h2', {}, data.name), data.version && tag(data.version));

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
  home: { load: () => call('api/state'), draw: drawProgress },
  lost: { load: () => call('api/state'), draw: drawLost },
  skipped: { load: () => call('api/state'), draw: drawSkipped },
  choose: { load: id => call(id ? 'api/title?id=' + id : 'api/state'), draw: (data, id) => (id ? drawTitle(data) : drawAction(data)) },
  label: {
    load: path => call(`api/label?path=${encodeURIComponent(path)}&turn=${(labelled[path] = labelled[path] || { turn: 0, answers: {} }).turn}`),
    draw: drawLabel, once: 'Reading a few lines from the video…',
  },
  history: { load: () => call('api/history'), draw: drawHistory },
  settings: {
    load: () => call('api/state'), draw: drawSettings,
    matters: data => [data.options, data.jellyfin_about, data.ai, data.solver, data.sonarr, data.counts.videos],
  },
};

function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  return [views[name] ? name : 'home', rest.filter(Boolean)];
}

// Pages about one title are opened from a list, and Back leads there again, to the same place on it.
const NAMES = { '': 'Overview', choose: 'Need action', lost: 'Not found', skipped: 'Skipped', history: 'History' };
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
    if (force === true || now !== shown) {
      shown = now;
      draw(view.draw(data, ...rest));
      if (restore) { scrollTo(0, restore); restore = 0; }
    }
    if (rest.length && data.name) document.title = `${data.name} · Subtitle Scraper`;
    if (data.counts) {
      const { action } = sorted(data), badge = document.querySelector('#action');
      badge.textContent = action;
      badge.hidden = !action;
      document.title = (action ? `(${action}) ` : '') + 'Subtitle Scraper' + (data.name && ` · ${data.name}`);
      document.querySelector('#server').textContent = data.name;
      showProgress(data);
    }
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

const draw = nodes => fill(page, nodes);

function fill(place, nodes) {  // the button that was just used keeps the focus
  const key = document.activeElement && document.activeElement.dataset.key;
  place.replaceChildren(...nodes.flat(5).filter(Boolean));
  const same = key && [...page.querySelectorAll('[data-key]')].find(node => node.dataset.key === key);
  if (same) same.focus({ preventScroll: true });
}

function open() {
  const [name] = route(), now = location.hash;
  if (inside(now) && here !== null && !inside(here)) back = { hash: here || '#/', y: scrollY };
  restore = here !== null && inside(here) && now === back.hash ? back.y : 0;
  here = now;
  const tab = inside(now) ? back.hash.replace(/^#\/?/, '') || 'home' : name;
  for (const link of document.querySelectorAll('nav a')) {
    if (link.dataset.page === tab) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  shown = '';
  page.replaceChildren(el('p', { className: 'sub' }, views[name].once || 'Loading…'));
  scrollTo(0, 0);
  refresh();
}

// --- progress ---------------------------------------------------------------------------------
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

const STAGES = [['search', 'Search'], ['download', 'Download'], ['timing', 'Timing'], ['ai', 'AI check'], ['done', 'Completed']];
const narrow = matchMedia('(max-width: 620px)');
const holding = new Map(), completed = new Map(), HOLD = 5000;
let known = null;

function drawStages(run) {  // the stages of one title, as a bar
  const at = STAGES.findIndex(([key]) => key === run.stage), open = run.state === 'open';
  const now = open && (run.steps[run.stage] || {}).at ? at + 1 : at;
  const sameDay = stamp => !run.ended || new Date(stamp * 1000).toDateString() === new Date(run.ended * 1000).toDateString();
  const time = stamp => (sameDay(stamp) ? new Date(stamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : when(stamp, true));
  return el('ol', { className: 'stages', 'aria-label': 'Stages' }, STAGES.map(([key, name], n) => {
    const step = run.steps[key] || {}, look = run.state === 'done' || n < now ? 'did' : n > now ? '' : open && !run.until ? 'doing' : 'stuck';
    const words = open && n === now ? [run.until ? `Tries again at ${when(run.until, true)}` : large(run.what)] : look ? [step.text, step.at > 0 && time(step.at)] : [];
    return el('li', { className: look, ...(n === now && open ? { 'aria-current': 'step' } : {}) }, name, words.filter(Boolean).map(text => el('div', { className: 'sub' }, text)));
  }));
}

function drawRun(run, details, acts, bar) {
  return el('div', { className: 'card run' }, el('div', { className: 'head-of' }, el('a', { className: 'name', href: titleLink(run.title), key: 'run' + run.title }, run.name), sub(details)),
    el('div', { className: 'acts' }, acts), drawStages(run), bar);
}

function drawNow(data, found) {
  const { progress } = data, cards = [], seen = progress.ended.map(run => [`${run.id}@${run.ended}`, run]);
  for (const [key, run] of seen) {  // what ended just now stays in view for a moment
    if (known && !known.has(key) && progress.clock - run.ended < 15) {
      holding.set(key, { run, until: Date.now() + HOLD });
      setTimeout(() => { if (route()[0] === 'home') refresh(true); }, HOLD + 50);
    }
  }
  known = new Set([...(known || []), ...seen.map(([key]) => key)]);
  for (const [key, { run, until }] of holding) {
    if (until <= Date.now() || progress.now.some(one => one.title === run.title)) holding.delete(key);
    else {
      cards.push(drawRun(run, { done: run.about, action: 'Moves to Need action', none: 'Moves to Not found' }[run.state], run.state === 'action' && button('Open', () => { location.hash = '#/choose'; }, { key: 'toaction' })));
    }
  }
  const reading = data.library.flatMap(library => library.now).find(job => job.worker === 'slow' && job.what === READING);
  for (const run of progress.now) {
    const acts = run.until ? (run.kind === 'review' ? goTo('Decide myself', run.title) : tryNow())
      : [run.kind !== 'add' && skip(run.title), ['online', 'subhd'].includes(run.kind) && !progress.held && button('Pause', does(() => call('api/hold', { on: true })), { key: 'hold' })];
    cards.push(drawRun(run, run.why || (run.redo ? 'Looking for another subtitle · the one you have stays until you choose' : run.about), acts, run.stage === 'timing' && reading && el('div', { className: 'track', key: 'slow' }, el('div'))));
  }
  const waiting = progress.waiting.length, card = (name, details, act) => cards.push(el('div', { className: 'card' }, el('div', { className: 'line' },
    el('div', { className: 'grow' }, el('div', { className: 'name' }, name), sub(details)), act)));
  if (progress.held) {
    card('Paused', [waiting > 0 && `${amount(waiting, 'title')} ${waiting === 1 ? 'keeps its' : 'keep their'} place`, 'New imports are still searched'],
      button('Resume', does(() => call('api/hold', { on: false })), { key: 'hold', className: 'main' }));
  } else if (!cards.length) {
    if (!data.counts.videos) card('Getting to know your library first', ['This can take a few minutes']);
    else if (waiting) card('Starts in a moment', [amount(waiting, 'title') + ' waiting']);
    else card(found.unsearched.length ? 'Nothing to do right now' : 'Everything is searched', [data.options.search_new ? 'New videos start by themselves' : 'Searching by itself is switched off in Settings']);
  }
  return cards;
}

const READING = 'finding out when people talk';  // how the library calls the work that belongs to the stage Timing
function drawLibrary(data) {  // the other work on the library, only while there is some
  const cards = [], card = (name, details, act, bar) => cards.push(el('div', { className: 'card' }, el('div', { className: 'line' },
    el('div', { className: 'grow' }, el('div', { className: 'name' }, name), sub(details)), act), bar));
  const pause = on => button(on ? 'Pause' : 'Resume', does(() => call('api/pause', { on })), { key: 'pause' });
  for (const library of data.library) {
    if (!library.working) { card('The library is not being worked on', ['Restart the container if this stays'], tag('Problem', 'bad')); continue; }
    if (library.paused) { card(library.stopped || 'Reading videos is paused', ['Searching waits too'], pause(false)); continue; }
    for (const job of library.now.filter(one => one.what !== READING)) {
      const slow = job.worker === 'slow';
      card((job.worker !== 'scan' && job.name) || 'Library', [large(job.what), slow && library.waiting > 0 && `${library.waiting} more waiting`], slow && pause(true),
        el('div', { className: 'track', key: job.worker }, el('div')));
    }
  }
  return cards;
}

function fold(key, name, content) {
  return el('details', { className: 'fold', open: opened.has(key), ontoggle: event => { if (event.target.open) opened.add(key); else opened.delete(key); } }, el('summary', { key: 'fold' + key }, el('span', {}, name)), content);
}

function drawCompleted({ done }) {
  const first = done.runs, oldest = first.length ? first[first.length - 1].ended : 0;
  for (const run of completed.values()) if (run.ended >= oldest) completed.delete(run.id);  // it may have been taken back
  for (const run of first) completed.set(run.id, run);
  const held = new Set([...holding.values()].map(({ run }) => run.id)), list = [...completed.values()].sort((a, b) => b.ended - a.ended);
  return fold('completed', `Recently added (${done.count})`, [
    list.filter(run => !held.has(run.id)).map(run => {
      const link = el('a', { className: 'name', href: titleLink(run.title), key: 'done' + run.id }, run.name), head = [el('span', { className: 'grow' }, link, ' ', el('span', { className: 'sub' }, run.about)), el('span', { className: 'sub' }, when(run.ended, true))];
      if (!narrow.matches) return el('div', { className: 'one' }, el('div', { className: 'line' }, head), drawStages(run));
      const key = 'done' + run.id;  // upright bars are long, so on a phone each opens on its own
      return el('details', { className: 'one', open: opened.has(key), ontoggle: event => { if (event.target.open) opened.add(key); else opened.delete(key); } }, el('summary', { key: 'open' + run.id }, head), drawStages(run));
    }),
    list.length < done.count && el('div', { className: 'line' }, button('Show older', does(async () => {
      for (const run of (await call('api/runs?before=' + list[list.length - 1].ended)).runs) completed.set(run.id, run);
    }), { className: 'plain', key: 'older' })),
  ]);
}

// The search in the library. Its field and results stay the same elements, so that typing isn't disturbed when the page is drawn again.
const hits = el('div', { className: 'hits' }), finder = el('input', { type: 'search', className: 'find', placeholder: 'Search your movies and shows', 'aria-label': 'Search your movies and shows',
  autocomplete: 'off', spellcheck: false, key: 'finder', oninput: () => { clearTimeout(typing); typing = setTimeout(findTitles, 200); } });
let typing = 0;

async function findTitles() {
  const words = finder.value.trim();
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

function drawProgress(data) {
  if (finder.value.trim()) findTitles();
  const { progress } = data, found = sorted(data), few = 8;
  const now = drawNow(data, found), number = (name, value, look) => el(look ? 'a' : 'div', { className: 'tile' + (look && value ? ' act' : ''), ...(look ? { href: '#/choose', key: 'tile' } : {}) }, el('div', { className: 'sub' }, name), el('b', {}, value));
  const all = new Map([...data.choose, ...data.hand.titles, ...data.missing].map(title => [title.id, title]));
  const waiting = progress.waiting.map(id => all.get(id)).filter(Boolean), list = opened.has('allwaiting') ? waiting : waiting.slice(0, few);
  return [
    el('div', { className: 'tiles four' }, number('Waiting', progress.waiting.length), number('In progress', progress.now.length), number('Need action', found.action, true),
      el('div', { className: 'tile wide' }, el('div', { className: 'sub' }, 'Completed'), el('div', { className: 'have' },
        el('div', {}, el('b', {}, data.have.films_done), sub(`of ${amount(data.have.films, 'movie')}`)), el('div', {}, el('b', {}, data.have.episodes_done), sub(`of ${amount(data.have.episodes, 'episode')}`))))),
    finder, hits, now, drawLibrary(data),
    waiting.length > 0 && fold('waiting', `Waiting (${progress.waiting.length})`, [
      list.map(title => row(named(title), titleLink(title.id), [title.version, !title.film && !title.episodes && (title.count === title.total ? `all ${amount(title.total, 'episode')}` : `${title.count} of ${amount(title.total, 'episode')}`)], skip(title.id))),
      waiting.length > few && el('div', { className: 'line' }, button(opened.has('allwaiting') ? 'Show fewer' : `Show all ${waiting.length}`,
        () => { if (!opened.delete('allwaiting')) opened.add('allwaiting'); refresh(true); }, { className: 'plain', key: 'allwaiting' }))]),
    progress.done.count > 0 && drawCompleted(progress),
  ];
}

const tryNow = () => button('Try now', does(() => call('api/resume', {})), { key: 'trynow' });
const offerLink = (offer, text, props) => site(text, offer.address, { key: offer.address, title: offer.title, ...props });

// --- need action ------------------------------------------------------------------------------
function drawAction(data) {
  const found = sorted(data), { until, why } = data.hand, few = 8;
  const section = (name, words, content) => [el('h3', {}, name), words && el('p', { className: 'sub intro' }, words), content];
  const short = (key, list, draw) => el('div', { className: 'rows hand' }, (opened.has(key) ? list : list.slice(0, few)).map(draw), list.length > few && el('div', { className: 'line' },
    button(opened.has(key) ? 'Show fewer' : `Show all ${list.length}`, () => { if (!opened.delete(key)) opened.add(key); refresh(true); }, { className: 'plain', key })));
  if (!found.action && !data.unread.length && !data.hand.dropped.length) return [el('h3', {}, 'Need action'), rows([], 'Nothing right now.')];
  const both = new Set(found.replace.filter(title => found.get.includes(title)).map(title => title.id)), shut = until > 0 && found.get.some(title => (title.offers || []).length);
  return [
    found.replace.length > 0 && section('Replace the video', 'Other episodes of the same season have Traditional Chinese inside the video. Search for these episodes in Sonarr (Interactive Search) and take the release named here. The app saves the Chinese after the import.',
      short('allreplace', found.replace, title => drawReplace(title, both.has(title.id)))),
    found.get.length > 0 && section(found.replace.length ? 'Or get a subtitle' : 'Get a subtitle', 'Found on a site that only lets people download. Open the page, download, and drop the file below as it is.', [
      shut && el('div', { className: 'line intro' }, el('div', { className: 'grow' }, sub(why, `Tries again by itself at ${when(until, true)}`)), tryNow()),
      short('allget', found.get, drawGet)]),
    (found.get.length > 0 || data.hand.dropped.length > 0) && drawDrop(data),
    found.refused.length > 0 && section('Found, but nothing fits', 'Downloads were checked and refused. Look at them, or skip the title.',
      short('allrefused', found.refused, title => row(named(title), titleLink(title.id), [title.version, title.note], goTo('Look', title.id), skip(title.id)))),
    found.unsure.length > 0 && section("The AI couldn't decide", '', short('allunsure', found.unsure, title => row(named(title), titleLink(title.id), [title.version, title.undecided], goTo('Compare', title.id)))),
    found.choose.length > 0 && section('Choose a subtitle', '', rows(found.choose.map(title => row(named(title), titleLink(title.id), [title.version, title.why],
      title.found ? tag(`${title.found} found`, 'warn') : tag('Nothing found yet'), goTo('Choose', title.id))))),
    data.labels.length > 0 && section('Which Chinese is this?', '', rows(labelRows(data.labels))),
    found.unsaved > 0 && section('Ready to be saved from the video', '', rows([row(amount(found.unsaved, 'video'), '', ['Has a built-in subtitle without a file next to it. New imports are done by themselves'],
      button('Save them', does(async () => { await call('api/save', {}); return 'Added to the work list'; }), { key: 'save' }))])),
    data.unread.length > 0 && section("Can't be read", '', rows(data.unread.map(video => row(video.name, '', [video.why])))),
  ];
}

function drawReplace(title, both) {
  const { other } = title, group = made => made.group || 'a release without a group in its name', groups = other.good.flatMap((made, n) => [n > 0 && ' or ', el('b', {}, made.group)]);
  return el('div', { className: 'line wrap' }, el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'replace' + title.id }, named(title)),
    sub(`You have ${other.now.map(group).join(' and ')}`, other.now[0].version),
    el('div', { className: 'sub' }, 'Look for ', groups, both && ' · a subtitle is listed below too')),
  other.link && site('Open in Sonarr', other.link, { className: 'button', key: 'sonarr' + title.id, 'aria-label': `Open ${title.name} in Sonarr` }), skip(title.id));
}

function drawGet(title) {
  const r3 = title.offers || [], hd = title.hd.links || [], first = r3[0], more = [...r3.slice(1).map(offer => [offer, `r3sub, ${offer.about}`]), ...(first ? hd.map(link => [link, `SubHD, ${link.title}`]) : []),
    ...(title.hd.more || []).map(link => [link, ['SubHD', link.label].filter(Boolean).join(', ')])], open = 'more' + title.id, many = !first && hd.length > 4;  // these get a line of their own
  const go = (text, address, details) => site(text, address, { className: 'button', key: address, title: details, 'aria-label': `${text}: ${title.name}` });
  return el('div', { className: 'line wrap' }, el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'get' + title.id }, named(title)),
    sub(!title.film && !title.episodes && (first || !/^\d+ of/.test(title.hd.about)) && `${amount(title.count, 'episode')} without Chinese`, first ? first.about : title.hd.about),
    many && el('div', { className: 'buttons' }, hd.map(link => go(link.label, link.address, link.title))),
    more.length > 0 && el('details', { open: opened.has(open), ontoggle: event => { if (event.target.open) opened.add(open); else opened.delete(open); } }, el('summary', { key: open }, amount(more.length, 'other')),
      more.map(([offer, text]) => el('div', { className: 'sub' }, site(text, offer.address, { key: 'm' + offer.address }), ' ', offer.title !== text && offer.title)))),
  first ? go('Open on r3sub', first.address, first.title) : !many && hd.map(link => go(link.label, link.address, link.title)));
}

function drawDrop(data) {
  const { dropped } = data.hand;
  return [dropBox('Drop all your downloads here, or click to choose', 'The app finds out which title each file is for. zip, rar, 7z, sup, srt or ass', dropAll, true),
    dropped.length > 0 && [el('h3', {}, 'Just dropped'), el('div', { className: 'rows' }, dropped.map(one => drawDropped(one, data)))]];
}

// --- not found, and skipped -------------------------------------------------------------------
const place = title => [title.version, !title.film && !title.episodes && (title.count === title.total ? `all ${amount(title.total, 'episode')}` : `${title.count} of ${amount(title.total, 'episode')}`)];
const searchFor = titles => call('api/search', { titles: titles.map(title => title.id) });
const again = (title, text) => button(text, does(async () => { await searchFor([title]); return 'It is searched next'; }), { key: 'search' + title.id });
const large2 = { className: 'button' };

function drawLost(data) {
  const { lost, unsearched } = sorted(data), { r3sub, subhd } = data.options;
  return [
    lost.length > 0 && [el('h3', {}, `Nothing on r3sub${subhd ? ' or SubHD' : ''}`), el('div', { className: 'rows' }, lost.map(title => row(named(title), titleLink(title.id),
      [...place(title), !(title.hd || {}).at && subhd && 'SubHD not searched yet', title.again > 0 && `next try ${when(title.again)}`], !subhd && search('SubHD', title, large2), search('Zimuku', title, large2), r3sub && again(title, 'Search again'), skip(title.id)))),
    drawDrop(data)],
    unsearched.length > 0 && [el('div', { className: 'head' }, el('h3', {}, 'Not searched yet'), r3sub && unsearched.length > 1 && button(`Search all ${unsearched.length}`, does(async () => {
      await searchFor(unsearched);
      return 'Searching. You can follow it under Overview';
    }), { key: 'all' })), rows(unsearched.map(title => row(named(title), titleLink(title.id), place(title), r3sub && again(title, 'Search'), skip(title.id))))],
    !lost.length && !unsearched.length && [el('h3', {}, 'Not found'), rows([], 'Nothing here.')],
  ];
}

function drawSkipped(data) {
  const { skipped } = sorted(data);
  return [el('h3', {}, 'Skipped by you'), rows(skipped.map(title => row(named(title), titleLink(title.id), place(title), search('SubHD', title, large2), search('Zimuku', title, large2), data.options.r3sub && again(title, 'Search'))),
    'Nothing here. Titles you skip are not searched or counted any more.'),
  skipped.length > 0 && [drawDrop(data), el('p', { className: 'sub', style: 'margin-top:10px' }, 'A file you drop is used for a skipped title too. Search takes the title off this list.')]];
}

function drawDropped(one, data) {
  const all = [...data.hand.titles, ...data.choose, ...data.missing].sort((a, b) => a.name.localeCompare(b.name));
  return row(one.name, one.title && titleLink(one.title), [one.text],
    { added: tag('Added', 'ok'), busy: tag('Checking'), problem: tag("Can't be used", 'bad') }[one.state] || '',
    one.state === 'look' ? [tag('Not added', 'warn'), button('Look', () => { location.hash = titleLink(one.title); }, { key: `look${one.id}-${one.title}` })] : '',
    one.state === 'ask' ? el('select', { 'aria-label': 'What is this file for?', key: 'for' + one.id, onchange: async event => {
      try { await call('api/assign', { drop: one.id, title: Number(event.target.value) }); } catch (error) { say(error.message); }
      refresh(true);
    } }, el('option', { value: '' }, 'What is this for?'), all.map(title => el('option', { value: title.id }, title.name))) : '');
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

function showProgress(data) {
  for (const library of data.library) {
    for (const job of library.now) {
      const bar = page.querySelector(`.track[data-key="${CSS.escape(job.worker)}"]`);
      if (bar) {
        bar.classList.toggle('unknown', job.percent === null && !library.paused);
        bar.firstChild.style.width = job.percent === null ? '' : job.percent + '%';
      }
    }
  }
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

// --- history ----------------------------------------------------------------------------------
const AI_STATES = {
  connected: ['Connected', 'ok'], checking: ['Checking', ''], off: ['Not used', ''], 'needs a model': ['Needs a model', 'warn'], 'not reachable': ['Not reachable', 'bad'],
  'key refused': ['Key refused', 'bad'], 'unknown model': ['Unknown address or model', 'bad'], "can't read pictures": ["Can't read pictures", 'bad'],
};

function drawHistory(data) {
  const by = entry => (entry.who === 'you' ? 'chosen by you' : entry.who === 'the words' ? 'by its words' : 'read by ' + entry.who);
  const change = track => `Track ${track.number}: ${track.old ? `"${track.old}" → ` : ''}"${track.new}"`;
  const open = data.labels.filter(entry => ['waiting', 'failed'].includes(entry.state)), done = data.labels.filter(entry => !open.includes(entry));
  const waiting = [
    ...open.map(entry => {
      const failed = entry.state === 'failed';
      return row(entry.name, '', [...entry.tracks.map(change), by(entry), failed ? entry.note
        : entry.note === 'torrent' ? "Its torrent is still active, so the label is changed once that's gone" : 'Changed in a few minutes'],
      tag(failed ? 'Problem' : 'Waiting', failed ? 'bad' : 'warn'), failed && button('Try again', does(() => call('api/retry', { path: entry.path })), { key: 'retry' + entry.id }));
    }),
    ...data.reading.map(name => row(name, '', [`Has a Chinese track without a clear label. The AI can't look at it now (${(AI_STATES[data.ai] || [data.ai])[0].toLowerCase()}), so it is tried again later`], tag('Waiting', 'warn'))),
  ];
  const undo = entry => button('Undo', does(async () => {
    await call('api/undo', { path: entry.path, label: entry.id });
    return 'The old label is back';
  }), { key: 'undo' + entry.id });
  const look = entry => button('Look', () => { location.hash = `#/label/${encodeURIComponent(entry.path)}`; }, { key: 'look' + entry.id });
  const finished = [
    ...done.map(entry => [entry.at, () => row(entry.name, '', entry.state === 'unsure' ? [entry.tracks.map(track => `Track ${track.number}`).join(', '), "the AI couldn't tell which Chinese it is", when(entry.at)]
      : [...entry.tracks.map(change), by(entry), when(entry.at)],
      tag({ unsure: 'Left as it is', done: 'Label changed', undone: 'Undone', old: 'Replaced since' }[entry.state], entry.state === 'done' ? 'ok' : ''), entry.state === 'done' ? undo(entry) : ['unsure', 'undone'].includes(entry.state) && look(entry))]),
    ...data.added.map(entry => [entry.at, () => row(entry.name, '', [entry.source.startsWith('cleaned up') ? 'Chinese ' + entry.source : ['Chinese added', entry.source], when(entry.at)], tag(entry.state === 'done' ? (entry.source.startsWith('cleaned up') ? 'Cleaned up' : 'Added') : 'Undone', entry.state === 'done' ? 'ok' : ''),
      entry.state === 'done' && button('Undo', does(async () => { await call('api/remove', { path: entry.path, placed: entry.id }); return 'Taken back. What was there before is in place again'; }), { key: 'remove' + entry.id }))]),
    ...data.events.map(event => [event.at, () => row(event.name, event.title && titleLink(event.title), [event.text, when(event.at)],
      tag({ ok: 'Saved', warn: 'Partly done', bad: 'Problem' }[event.tone], event.tone === 'ok' ? '' : event.tone))]),
  ].sort((a, b) => b[0] - a[0]).slice(0, 150).map(([, make]) => make());
  return [waiting.length > 0 && [el('h3', { style: 'margin-top:0' }, 'Waiting'), rows(waiting)],
    el('h3', waiting.length ? {} : { style: 'margin-top:0' }, 'Done'), rows(finished, 'Nothing yet.')];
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
  return [
    el('h3', { style: 'margin-top:0' }, 'Subtitles to keep'),
    el('div', { className: 'rows' },
      setting('Traditional Chinese', ['Never Simplified or Cantonese'], check('zh', options.keep.zh, on => ({ keep: { ...options.keep, zh: on } }))),
      setting('English', ["With sound descriptions only if there's nothing else"], check('en', options.keep.en, on => ({ keep: { ...options.keep, en: on } })))),
    el('h3', {}, 'New downloads'),
    el('div', { className: 'rows' },
      setting('Save built-in subtitles after each import', [], check('save_new', options.save_new, on => ({ save_new: on }))),
      setting('Search online when Chinese is missing', ['New imports again after 1, 3, 7 and 14 days, and everything that is still missing once a month. Not what you skipped'], check('search_new', options.search_new, on => ({ search_new: on }))),
      setting('When something is found', [data.ai.state === 'off' && options.approve === 'ai' && 'No AI is connected yet, so the app asks you'],
        select('approve', options.approve, [['ai', 'Let the AI decide'], ['timing', 'Use it if timing matches'], ['me', 'Ask me first']], value => ({ approve: value }))),
      setting('Preferred type', [], select('prefer', options.prefer, [['sup', 'PGS, then SRT'], ['srt', 'SRT, then PGS']], value => ({ prefer: value })))),
    el('h3', {}, 'Where to search'),
    el('div', { className: 'rows' },
      setting('r3sub', ['Searched by the app, one page every 5 seconds. When r3sub only lets browsers download, you get a direct link to the best match'], check('r3sub', options.r3sub, on => ({ r3sub: on }))),
      drawSolver(data.solver),
      setting('SubHD', ['Searched when r3sub has nothing good. The site only lets people download, so you get a link to the best match, and the app does the rest with the file'], check('subhd', options.subhd, on => ({ subhd: on }))),
      row('Zimuku', '', ["Doesn't let apps in at all, so you search and download there. The app does the rest with the file"], tag('By hand'))),
    el('h3', {}, 'AI'), drawAI(data.ai),
    el('h3', {}, 'Track labels'),
    el('div', { className: 'rows' }, setting('Fix unclear Chinese labels in the video',
      ['Changes only the label, never picture, sound or subtitles. Files that a torrent still uses wait until it\'s gone'], check('fix', options.fix_labels, on => ({ fix_labels: on })))),
    el('h3', {}, 'Library'),
    el('div', { className: 'rows' }, row('Look for new videos', '', ['Also done by itself every day at 05:20'], button('Look now', does(async () => { await call('api/scan', {}); return 'Looking'; })))),
    el('h3', {}, 'Jellyfin'),
    drawJellyfin(data.jellyfin_about, data.counts.videos),
    el('h3', {}, 'Radarr and Sonarr'),
    el('div', { className: 'rows' }, drawSonarr(data.sonarr), el('div', { className: 'line' }, el('div', { className: 'grow' }, 'Tells the app about a new video right away',
      sub('Without this, new videos are found once a day at 05:20. Add the link under Settings, Connect, Webhook, with only "On File Import" and "On File Upgrade" ticked'), links))),
  ];
}

function drawJellyfin(jellyfin, videos) {
  const states = { connected: ['Connected', 'ok'], 'no key': ['Needs an address and a key', 'warn'], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] };
  const now = { address: jellyfin.address, key: '', folder: jellyfin.folder, ...jellyfinDraft }, connected = jellyfin.state === 'connected';
  const field = (name, label, placeholder) => el('input', { type: name === 'key' ? 'password' : 'text', value: now[name], placeholder, autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: 'jellyfin' + name, oninput: event => { jellyfinDraft = { ...jellyfinDraft, [name]: event.target.value }; } });
  const line = (label, details, input, more) => el('div', { className: 'line wide' }, el('div', { className: 'grow' }, label, sub(details), more), input);
  const byHand = el('details', { className: 'how', open: opened.has('jellyfinhow'), ontoggle: event => { if (event.target.open) opened.add('jellyfinhow'); else opened.delete('jellyfinhow'); } },
    el('summary', { key: 'jellyfinhow' }, 'How to find it yourself'),
    el('ol', { className: 'sub' }, el('li', {}, 'In Jellyfin, open any film that is on this server.'), el('li', {}, 'Open its ⋮ menu and choose Media Info.'),
      el('li', {}, 'Look at Path, for example ', el('code', {}, el('b', {}, '/data/media'), '/movies/Tenet (2020)/Tenet (2020).mkv')),
      el('li', {}, 'Copy only the part before /movies or /tv. Here that is ', el('code', {}, el('b', {}, '/data/media')))));
  const matched = connected && jellyfin.found !== null && (jellyfin.found ? sub(`Jellyfin has ${jellyfin.found} of ${amount(videos, 'video')} there, for example ${jellyfin.example}`)
    : sub(jellyfin.folder ? 'None of your videos is in that folder in Jellyfin. Empty the field and save, and the app looks for the right one' : "The app couldn't find your videos in Jellyfin. Does a library there have the same files?"));
  return el('div', { className: 'rows' },
    line('Address', ['After adding a subtitle, the app asks Jellyfin to look at that one video again. The subtitle then shows up without a library scan'], field('address', 'Address of Jellyfin', 'http://…:8096')),
    line('API key', ['Make one in Jellyfin under Dashboard, API Keys. It stays on the server and is never shown again'], field('key', 'Jellyfin API key', jellyfin.key ? 'Saved' : 'Paste the key here')),
    line('Media folder in Jellyfin', ['The same video can have another path in Jellyfin than in this app. With the wrong folder, new subtitles are saved but Jellyfin is never told about them.', 'Leave this empty, and the app finds it by comparing file names'].join(' '),
      field('folder', 'Media folder in Jellyfin', 'Empty: found by itself'), byHand),
    el('div', { className: 'line' }, el('div', { className: 'grow' }, tag(...(connected && jellyfin.found === 0 ? ['Connected, but no videos found', 'warn'] : states[jellyfin.state] || [jellyfin.state, 'bad'])), matched),
      button('Save and test', does(async () => {
        const { state, found } = await call('api/jellyfin', { address: jellyfin.address, folder: jellyfin.folder, key: '', ...jellyfinDraft });
        jellyfinDraft = null;
        return state !== 'connected' ? `Saved, but: ${(states[state] || [state])[0].toLowerCase()}` : found ? 'Jellyfin is connected, and your videos were found' : 'Jellyfin is connected, but your videos were not found there';
      }), { key: 'savejellyfin' })));
}

function drawSonarr(sonarr) {
  const states = { connected: ['Connected', 'ok'], 'no key': sonarr.address ? ['Without a key', 'warn'] : ['Not used', ''], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] };
  const now = { address: sonarr.address, key: '', ...sonarrDraft };
  const field = (name, label, placeholder) => el('input', { type: name === 'key' ? 'password' : 'text', value: now[name], placeholder, autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: 'sonarr' + name, oninput: event => { sonarrDraft = { ...sonarrDraft, [name]: event.target.value }; } });
  return el('div', { className: 'line' }, el('div', { className: 'grow' }, 'Open in Sonarr',
    sub('For the button at episodes that another release has Chinese for. The key is under Settings, General in Sonarr. It is only used to find the page of a show; without it, the button opens Sonarr itself. Nothing is downloaded or changed by the app'),
    el('div', { className: 'field' }, field('address', 'Address of Sonarr', 'http://…:8989'), field('key', 'Sonarr API key', sonarr.key ? 'Key: saved' : 'API key'), button('Save and test', does(async () => {
      const { state, shows } = await call('api/sonarr', { address: sonarr.address, key: '', ...sonarrDraft });
      sonarrDraft = null;
      return state === 'connected' ? `Sonarr is connected, with ${amount(shows, 'show')}` : state === 'no key' ? 'Saved' : `Saved, but: ${(states[state] || [state])[0].toLowerCase()}`;
    }), { key: 'savesonarr' }))), tag(...(states[sonarr.state] || [sonarr.state, 'bad'])));
}

function drawSolver(solver) {
  const states = { connected: ['Connected', 'ok'], off: ['Not used', ''], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'], 'something else answers': ["That isn't FlareSolverr", 'bad'] };
  return el('div', { className: 'line' }, el('div', { className: 'grow' }, 'FlareSolverr', sub('Gets past r3sub\'s browser check, so you don\'t have to download yourself. Use one on the same internet connection as this app. Leave empty to go without'),
    el('div', { className: 'field' }, el('input', { type: 'text', value: solverDraft === null ? solver.address : solverDraft, placeholder: 'http://…:8191', autocomplete: 'off', spellcheck: false, 'aria-label': 'Address of FlareSolverr', key: 'solver',
      oninput: event => { solverDraft = event.target.value; } }),
    button('Save and test', does(async () => {
      const { state } = await call('api/solver', { address: solverDraft === null ? solver.address : solverDraft });
      solverDraft = null;
      return { connected: 'FlareSolverr is connected', off: 'Saved. The app goes without FlareSolverr' }[state] || `Saved, but: ${(states[state] || [state])[0].toLowerCase()}`;
    }), { key: 'savesolver' }))), tag(...(states[solver.state] || [solver.state, 'bad'])));
}

function drawAI(ai) {
  const now = draft || { address: ai.address, model: ai.model, key: '' }, type = (name, value) => { draft = { ...now, ...draft, [name]: value }; };
  const field = (name, label, more) => el('input', { type: name === 'key' ? 'password' : 'text', value: now[name], autocomplete: 'off', spellcheck: false, 'aria-label': label,
    key: 'ai' + name, oninput: event => type(name, event.target.value), ...more });
  const line = (label, details, input) => el('label', { className: 'line wide' }, el('div', { className: 'grow' }, label, sub(details)), input);
  const listed = ai.models.length > 0 && now.address === ai.address;
  return el('div', { className: 'rows' },
    line('Address', ['Reads picture subtitles, and checks that a download says the same as the video. Any OpenAI-compatible API with a model that can see pictures. Only a few subtitle lines are sent there. Without it, the app asks you'],
      field('address', 'Address', { placeholder: 'http://…:8000/v1' })),
    line('Model', [], listed ? el('select', { key: 'aimodel', onchange: event => type('model', event.target.value) },
      [...new Set([now.model, ...ai.models])].filter(Boolean).map(name => el('option', { value: name, selected: name === now.model }, name)))
      : field('model', 'Model', { placeholder: 'Empty: the first one it has' })),
    line('Key', ["Leave empty if it doesn't need one"], field('key', 'Key', { placeholder: ai.key ? 'Saved' : 'None' })),
    el('div', { className: 'line' }, el('div', { className: 'grow' }, tag(...(AI_STATES[ai.state] || [ai.state, 'bad'])), ' ',
      ai.state === 'connected' && ai.took > 0 && el('span', { className: 'sub' }, `read a test picture in ${ai.took} s`)),
    button('Save and test', does(async () => {
      const { state } = await call('api/ai', { address: '', model: '', key: '', ...now, ...draft });
      draft = null;
      return { connected: 'The AI can read subtitles', off: 'Saved. The app asks you instead' }[state] || `Saved, but: ${(AI_STATES[state] || [state])[0].toLowerCase()}`;
    }))));
}

addEventListener('hashchange', open);
narrow.addEventListener('change', () => refresh(true));
document.addEventListener('visibilitychange', () => { if (!document.hidden && !views[route()[0]].once) refresh(); });
open();
