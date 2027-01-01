'use strict';
// Asks the app how things are every few seconds, and draws the page again when something changed.
// Names and texts from websites and files are only ever added as text, never as HTML.
const page = document.querySelector('#page'), lost = document.querySelector('#lost'), note = document.querySelector('#note');
const work = document.querySelector('#work');
let shown = '', timer = 0, noteTimer = 0;
const opened = new Set(), picked = {}, looks = {}, labelled = {}, answers = new Map();
const BIGGEST = 200 * 1024 * 1024;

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
};
const search = (name, title, props) => site(name, SITES[name](title), { key: name + title.id, 'aria-label': `Find ${title.name} on ${name}`, ...props });

// Which film this page is about. It stays in view while scrolling.
const film = data => el('div', { className: 'film' }, el('a', { className: 'button back', href: back.hash, key: 'back' }, `← ${NAMES[first(back.hash)] || 'Library'}`), el('h2', {}, data.name), data.version && tag(data.version));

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

// A click that talks to the app. Its button turns and says what happens until that is through, also when the page is drawn again in
// between, and can't be pressed twice. What came of it is said on the page if it was about one title, and in a note otherwise.
const pause = time => new Promise(done => { setTimeout(done, time); });
const working = new Map(), locked = new Set(), running = new Map();  // by the button's key: what it says, and what else waits for it. running: the same by title
let kept = null, listNow = [];  // the title that was last worked on, which stays in its list until another one is opened
const DOING = [[/^Fix/, 'Fixing'], [/^Only make/, 'Setting it'], [/^(Move|Adjust$)/, 'Moving'], [/^(Adjust and|Fix and|Use)/, 'Adding'], [/^(Start|Search|Find|Look for more|Check|Try again|Resume)/, 'Starting'], [/^(Save and test)/, 'Testing'], [/^(Save|Schedule|Leave as|Keep what)/, 'Saving'],
  [/^Undo/, 'Undoing'], [/^Skip/, 'Skipping'], [/^Delete/, 'Deleting'], [/^Remove|^Dismiss/, 'Removing'], [/^Stop/, 'Stopping'], [/^Pause/, 'Pausing'], [/^Cancel/, 'Cancelling'], [/^Send/, 'Sending'], [/^Look now/, 'Looking'], [/^Clean/, 'Cleaning up'], [/^Take back/, 'Taking back'], [/^Try now/, 'Trying'], [/^Disconnect/, 'Disconnecting']];

function turn(node, words) {
  if (!node.classList.contains('works')) {
    node.style.minWidth = `${node.offsetWidth}px`;
    node.classList.add('works');
    node.setAttribute('aria-busy', 'true');
    node.replaceChildren(el('i', { className: 'spin' }), el('span', {}, words));
  } else if (node.lastChild.textContent !== words) node.lastChild.textContent = words;
  node.disabled = true;
  const area = node.closest('.one');  // nothing else about this title until it is through
  if (area) for (const other of area.querySelectorAll('button:not(.works), input')) if (!other.disabled && !other.closest('.eps, .whom, .drop')) { other.disabled = true; locked.add(other); }
}
function turnAll() {
  for (const node of working.size ? document.querySelectorAll('button[data-key]') : []) if (working.has(node.dataset.key)) turn(node, working.get(node.dataset.key));
}

// Wait until the app has done what was sent to it. told: says how far it is, if it is about several videos
async function ended(works, told) {
  for (;;) {
    if (!works || !works.length) return;
    const { left, failed } = await call('api/works?ids=' + works.join());
    if (!left && failed.length) throw new Error(works.length === 1 ? failed[0] : `${failed.length} of ${works.length} didn't work. ${failed[0]}`);
    if (!left) return;
    if (told && works.length > 1) told(`${works.length - left + 1} of ${works.length}`);
    await pause(600);
  }
}

// work gets a function that changes the words on the button. It returns what a note says, or { done, text } for what stays on the page
const does = work => async event => {
  const node = event.currentTarget, { key } = node.dataset, name = node.textContent, area = node.closest('.one'), id = area && Number(area.dataset.title);
  if (working.has(key)) return;
  const mine = kept = id > 0 ? { id, tab: area.dataset.tab, at: listNow.findIndex(one => one.id === id), entry: listNow.find(one => one.id === id) } : null;
  const tell = words => {
    working.set(key, words);
    if (mine) running.set(id, words);
    if (node.isConnected) turn(node, words);
    turnAll();
  };
  tell((DOING.find(([start]) => start.test(name)) || [0, name])[1]);
  if (mine) refresh(true);  // the list says it as well
  let result, wrong = '', about = '';
  try {
    [result] = await Promise.all([work(tell), pause(400)]);  // long enough to be seen
  } catch (error) {
    wrong = error instanceof TypeError ? "The app doesn't answer" : error.message;
    about = error.about;
  }
  working.delete(key);
  for (const other of locked) other.disabled = false;
  locked.clear();
  if (node.isConnected) {
    node.classList.remove('works');
    node.removeAttribute('aria-busy');
    node.style.minWidth = '';
    node.disabled = false;
    node.textContent = name;
  }
  if (mine) running.delete(id);
  const now = mine && !kept && page.querySelector(`.one[data-title="${id}"]`);
  if (now && now.dataset.tab === mine.tab) kept = mine;  // the user was somewhere else meanwhile, and is back
  if (mine && kept === mine && (wrong || result && result.done)) Object.assign(mine, wrong ? { wrong, about } : result);
  else {
    if (kept === mine) kept = null;
    const words = wrong || (typeof result === 'string' ? result : result && result.done && `${result.done}. ${result.text}`);
    if (words) say(mine && mine.entry && typeof result !== 'string' ? `${mine.entry.name}: ${words}` : words);
  }
  refresh(true);
};

// --- pages ------------------------------------------------------------------------------------
const views = {
  home: { load: () => call('api/state'), draw: drawHome },
  library: { load: loadShelf, draw: drawShelf },
  choose: { load: id => call('api/title?id=' + id), draw: drawTitle },
  label: {
    load: path => call(`api/label?path=${encodeURIComponent(path)}&turn=${(labelled[path] = labelled[path] || { turn: 0, answers: {} }).turn}`),
    draw: drawLabel, once: 'Reading a few lines from the video…',
  },
  uploads: { load: () => call('api/uploads'), draw: drawUploads },
  history: { load: () => call('api/history'), draw: drawHistory },
  settings: {
    load: () => call('api/state'), draw: drawSettings,
    matters: data => [data.options, data.jellyfin_about, data.plex_about, data.agent, data.ai, data.solver, data.sonarr, data.radarr, data.counts.videos],
  },
};

const MOVED = { lost: 'lost', skipped: 'skipped', tools: 'all', trimming: 'all', delay: 'all', choose: 'todo' };  // addresses of older versions
function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  return [views[name] ? name : 'home', rest.filter(Boolean)];
}

// Pages about one title are opened from a list, and Back leads there again, to the same place on it.
const NAMES = { '': 'Overview', library: 'Library', history: 'History', uploads: 'History', settings: 'Settings' }, first = hash => hash.replace(/^#\/?/, '').split('/')[0];
const inside = hash => /^#\/(choose|label)\/./.test(hash);
let here = null, back = { hash: '#/library/todo', y: 0 }, restore = 0;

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
    if (name === 'library') { drawNow(data.state); comparing(data.state); }
    if (rest.length && data.name) document.title = `${data.name} · ZHanter`;
    if (name === 'library' || data.counts) everywhere(name === 'library' ? data.state : data);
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
  if (!route()[1].length || route()[0] === 'library') document.title = (action ? `(${action}) ` : '') + 'ZHanter' + (data.name && ` · ${data.name}`);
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

let listed = '', tapped = null, fromList = false;
// In a narrow window a title opens in the list itself. Going back closes it, however many were opened one after the other
function unfold(event, link, isOpen) {
  if (event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  const node = event.currentTarget;
  tapped = { key: node.dataset.key, top: node.getBoundingClientRect().top };
  if (isOpen && fromList) { fromList = false; history.back(); }
  else if (isOpen) location.replace(link);
  else if (node.parentNode.querySelector('.unfolded')) location.replace(link);
  else { fromList = true; location.hash = link; }
}
function draw(nodes) {  // the list of titles stays where it was scrolled to
  const at = [...page.querySelectorAll('.picks')].map(list => list.scrollTop)[0] || 0;
  fill(page, nodes);
  const list = page.querySelector('.picks');
  if (!list) return;
  list.scrollTop = at;
  if (!wide.matches) {  // the row that was pressed stays where it was, although another one closed above it
    const row = list.querySelector('.unfolded'), old = tapped;
    tapped = null;
    if (old) {
      const same = [...list.children].find(node => node.dataset.key === old.key);
      if (same) scrollBy(0, same.getBoundingClientRect().top - old.top);
    } else if (row && location.hash !== listed) scrollTo(0, row.getBoundingClientRect().top + scrollY - document.querySelector('header').offsetHeight - 8);
    listed = location.hash;
    return;
  }
  const now = list.querySelector('[aria-current]');
  if (!now || location.hash === listed) return;
  listed = location.hash;  // one that was opened from somewhere else is brought into view, once
  const box = list.getBoundingClientRect(), one = now.getBoundingClientRect();
  if (one.top < box.top || one.bottom > box.bottom) list.scrollTop += one.top - box.top - (box.height - one.height) / 2;
}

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
      turnAll();
      return;
    }
    if (list.includes(slot)) list[list.indexOf(slot)] = slot.real; else slot.replaceWith(slot.real);
  }
  place.replaceChildren(...list);
  const same = key && [...place.querySelectorAll('[data-key]')].find(node => node.dataset.key === key);
  if (same) same.focus({ preventScroll: true });
  turnAll();
}

function open() {
  const [name] = route(), now = location.hash, old = first(now);
  if (MOVED[old] && !inside(now)) { location.replace(shelfLink(MOVED[old])); return; }
  const near = name === 'library' && here !== null && first(here) === 'library';  // only another title or tab, so the page stays
  if (inside(now) && here !== null && !inside(here)) back = { hash: here || '#/', y: scrollY };
  restore = here !== null && inside(here) && now === back.hash ? back.y : 0;
  const before = here || '';
  here = now;
  if (now !== '#/history') allChanges();
  let tab = inside(now) ? first(back.hash) || 'home' : name;
  if (tab === 'uploads') tab = 'history';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.dataset.page === tab) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  if (near) {
    const other = now.split('/')[2] !== before.split('/')[2];  // another tab
    if (!wide.matches && other) scrollTo(0, 0);
    if (other || !now.split('/')[3]) fromList = false;
    refresh(true);
    return;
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

const underWay = one => Boolean(one) && ['wait', 'compare'].includes(one.state);  // a link that the agent got

// Where every title belongs: waiting and in progress come from the app, everything else is for the user or was not found.
function sorted(data) {
  const { progress } = data, moving = new Set([...progress.waiting, ...progress.now.map(run => run.title)]);
  for (const one of Object.values(data.sent)) if (underWay(one)) moving.delete(one.title);  // it stays in its list while a file from the agent is compared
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
  const ids = (...lists) => [...new Set(lists.flat().map(title => (typeof title === 'object' ? title.id : Number(title))))];
  const decided = title => !((title.doubts || []).length && title.doubts.length >= title.count);  // one that only waits for a decision doesn't need another subtitle
  found.groups = { extra: data.extras || [], found: ids([...data.timings, ...data.adverts].map(one => one.title).filter(id => !moving.has(id)), found.choose, found.unsure, found.refused, data.labels.map(one => one.title)), get: ids([...found.replace, ...found.get].filter(decided)), sound: ids(Object.keys(data.sounds)),
    new: ids(found.unsearched, Object.keys(data.unsaved)), errors: ids(data.trims.filter(one => one.state === 'stuck').map(one => one.title), data.unread.map(one => one.title), data.wrongs.map(one => one.title)) };
  found.action = Object.entries(found.groups).reduce((sum, [key, list]) => sum + (key === 'extra' ? 0 : list.length), 0);  // extra tracks do no harm
  return found;
}

// --- the bar at the bottom --------------------------------------------------------------------
const STAGES = [['search', 'Search'], ['download', 'Download'], ['timing', 'Timing'], ['ai', 'LLM'], ['done', 'Completed']];
const HOLD = 15000, holding = new Map(), SAVED = /^(Chinese(?: and English)?) saved from the video/;
let known = null, unfolded = false, showing = '', worked = '';

const steps = (names, now, look, part) => el('ol', { className: 'steps', 'aria-label': 'Stages' }, names.map((name, n) => el('li', {
  className: n < now ? 'did' : n === now ? look : '', style: `--part:${part || 45}%`, ...(n === now ? { 'aria-current': 'step' } : {}) }, el('span', {}, name))));

function stages(run) {  // a new video may have been trimmed before anything else
  const first = run.trimmed ? 1 : 0, names = [...(first ? ['Trim'] : []), ...STAGES.map(([, name]) => name)], at = first + STAGES.findIndex(([key]) => key === run.stage);
  if (first && innerWidth <= 620) names[5] = 'Done';
  if (run.state === 'done') return steps(names, names.length);
  if (run.state !== 'open') return steps(names, at, 'stuck');
  return steps(names, (run.steps[run.stage] || {}).at ? at + 1 : at, run.until || run.paused || run.waits ? 'stuck' : 'doing');
}

const MARKS = { ok: ['✓', 'done'], look: ['!', 'needs you'], now: ['', 'now'], '': ['', 'not yet'] };
const across = count => Math.max(4, Math.ceil(count / Math.ceil(count / 6)));  // even lines of six at most, fewer if the window is narrow
const episodeList = run => el('ul', { className: 'epl', style: `--across:${across(run.episodes.length)}` }, run.episodes.map(one => el('li', { className: 'e-' + (one.look === 'now' && run.paused ? 'stop' : one.look || 'none') },
  el('i', { 'aria-hidden': 'true' }, MARKS[one.look][0]), one.look === 'look' ? el('a', { href: shelfLink('found', run.title), key: 'ep' + one.name, title: 'Show it in To do', onclick: fold }, one.name) : one.name,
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
  const queue = next.length > 0 && ['Up next', [next.slice(0, 3).map(title => el('a', { className: 'go', href: shelfLink('all', title.id), key: 'next' + title.id }, named(title))), next.length > 3 && sub(`and ${next.length - 3} more`)]];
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
      facts: about({ ...run, what: '' }), acts: [asks && !run.episodes.some(episode => episode.look === 'look') && button('Show in To do', () => { fold(); location.hash = shelfLink(groupOf(data, run.title), run.title); }),
        run.added > 0 && button('Show history', () => { fold(); jump('#/history', run.title); })] };
  };
  const running = run => {
    const at = run.episodes.findIndex(episode => episode.name === run.episode);
    return { key: 'run' + run.title, dot: run.until ? 'warn' : '', name: nameOf(run), version: run.version, bar: stages(run), side: run.until ? tag('Waits', 'warn') : run.waits ? run.waits : at >= 0 && run.episodes.length > 1 && `${at + 1} of ${run.episodes.length}`,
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
  const now = doing(data), [name, [, one]] = route(), above = name === 'home' || name === 'library' && (wide.matches || !one);  // these pages have it above their lists
  work.hidden = !now || above;
  if (!now || above) { showing = worked = ''; unfolded = false; return; }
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
let typing = 0;

const day = at => {
  const date = new Date(at * 1000), ago = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(at * 1000).setHours(0, 0, 0, 0)) / 86400000);
  return ago === 0 ? 'Today' : ago === 1 ? 'Yesterday' : numbers(date, ago > 300);
};
const heads = (...names) => el('div', { className: 'hd' }, names.map(name => el('span', {}, name)));

function standing(entry, data, found) {  // how a new video is getting on
  const has = list => list.find(title => title.id === entry.id);
  if (entry.good === entry.total) return data.sounds[entry.id] ? tag('To do', 'warn') : tag('Clean', 'ok');
  if (has(found.skipped)) return tag('Skipped');
  if (data.progress.now.some(run => run.title === entry.id)) return tag('Searching', 'blue');
  if (data.progress.waiting.includes(entry.id)) return tag('Waiting');
  const asks = has([...found.choose, ...found.unsure, ...found.replace, ...found.get, ...found.refused]);
  if (asks) return tag(!asks.film && (asks.doubts || []).length ? `${asks.doubts.length} to do` : 'To do', 'warn');
  return has(found.lost) ? tag('Not found') : entry.good ? tag(`${entry.good} of ${entry.total}`) : tag('Waiting');
}

function drawHome(data) {
  const { progress, have, newest } = data, found = sorted(data), few = 10, all = opened.has('allnew');
  const broken = data.library.some(library => !library.working);
  const number = (name, value, page, look) => el(page ? 'a' : 'div', page ? { href: page, key: 'number' + name } : {}, el('span', {}, name), el('b', { className: look && value ? 'amber' : '' }, value));
  const share = (name, done, total) => el('div', { className: 'big' }, el('span', {}, name), el('b', {}, done, ' ', el('small', {}, `/ ${total}`)), el('div', { className: 'meter' }, el('i', { style: `width:${total ? 100 * done / total : 0}%` })));
  const fresh = entry => {
    const name = entry.name + (entry.episodes ? ` · ${entry.episodes}` : ''), more = { className: 'new', href: shelfLink('all', entry.id), key: `new${entry.id}@${entry.at}` };
    return wide.matches ? el('a', more, el('span', { className: 't' }, name), el('span', { className: 'kind' }, entry.version), standing(entry, data, found), el('time', {}, day(entry.at)))
      : el('a', more, el('span', { className: 't' }, name, ' ', el('span', { className: 'kind' }, el('span', { className: 'small-only' }, day(entry.at) + (entry.version && ' · ')), entry.version)), standing(entry, data, found), el('time', {}, day(entry.at)));
  };
  drawNow(data);
  return [
    el('div', { className: 'sum' }, number('To do', found.action, shelfLink('todo'), true), number('Not found', found.lost.length, shelfLink('lost')), number('Skipped', found.skipped.length, shelfLink('skipped')),
      share('Movies', have.films_done, have.films), share('TV episodes', have.episodes_done, have.episodes)),
    broken && el('div', { className: 'card notice' }, 'The library is not being worked on', sub('Restart the container if this stays')),
    !data.counts.videos && el('div', { className: 'card notice' }, 'Getting to know your library first', sub('This can take a few minutes')),
    !data.options.search_new && el('div', { className: 'card notice' }, 'New videos are not searched by themselves', sub('You can switch that on in Settings')),
    columns(part('left', el('h3', {}, 'Progress'), nowBox, drawPlanned(data.trims), drawFinished(data.finished)),
      part('right', el('h3', {}, 'New in your library'),
        el('div', {}, el('div', { className: 'rows fresh' }, newest.length > 0 && heads(...(wide.matches ? ['Title', 'Version', 'Status', 'Added'] : ['Title', 'Status', 'Added'])),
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
  for (const one of data.works) jobs.push({ kind: one.kind, name: one.name, about: [one.about, one.more > 0 && `${one.more} more after this`], act: el('i', { className: 'spin' }) });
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
  return finished.length > 0 && [el('h3', {}, 'Last finished'), el('div', { className: 'rows' }, finished.map(one => el('div', { className: 'pair' }, el('div', { className: 'grow' }, one.name, sub(one.words, one.videos > 1 && amount(one.videos, 'episode'))), el('time', {}, time(one.at)))),
    el('div', { className: 'pair' }, el('a', { href: '#/history', key: 'morefinished', onclick: allChanges }, 'Show more in History')))];
}

const tryNow = () => button('Try now', does(() => call('api/resume', {})), { key: 'trynow' });
const offerLink = (offer, text, props) => site(text, offer.address, { key: offer.address, title: offer.title, ...props });

function drawFiles(data, found) {  // the files of the last day that the app couldn't use, those for one title together
  const told = new Set([...found.unsure, ...found.choose, ...found.refused].map(title => title.id)), groups = new Map();
  for (const one of data.hand.dropped) {
    if (['added', 'busy'].includes(one.state) || one.state === 'look' && told.has(one.title)) continue;
    const key = one.title ? `${one.title} ${one.text}` : one.id;
    groups.set(key, [...(groups.get(key) || []), one]);
  }
  return groups.size > 0 && el('div', { className: 'loose' }, rows([...groups.values()].map(same => drawDropped(same[0], data, same))));
}

function drawDropped(one, data, same) {
  const all = [...data.hand.titles, ...data.choose, ...data.missing].sort((a, b) => a.name.localeCompare(b.name));
  return row(one.name, one.title && shelfLink('all', one.title), [same.length > 1 && amount(same.length, 'file'), one.text], one.state === 'problem' ? tag("Can't be used", 'bad') : '',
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

const FILES = 'zip, rar, 7z, srt, ass or sup';
function dropBox(text, more, send, many) {
  const box = el('label', { className: 'drop', title: FILES }, el('span', { className: 'up' }, text), [more].flat().filter(Boolean).map(line => sub(line)),
    el('input', { type: 'file', multiple: Boolean(many), accept: '.srt,.ass,.ssa,.sup,.zip,.rar,.7z', key: 'file', onchange: event => send([...event.target.files]) }));
  box.firstChild.insertAdjacentHTML('afterbegin', '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 13V3.5M6.2 7 10 3.2 13.8 7M3.5 12.5v3a1.5 1.5 0 0 0 1.5 1.5h10a1.5 1.5 0 0 0 1.5-1.5v-3"/></svg>');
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
  const go = (text, address, given, message, leave) => button(text, does(async () => { await ended((await call(address, given)).works); if (leave) location.hash = back.hash; return message; }));
  const parts = [
    film(title),
    sub(title.redo ? 'looking for another subtitle' : missing > 0 && (title.film ? 'no Chinese yet' : `${amount(missing, 'episode')} without Chinese`), compared),
    problems.map(video => el('p', { className: 'sub' }, title.film ? video.problem : `${video.name}: ${video.problem}`)),
    title.film && title.videos[0] && sub(title.videos[0].file),
  ];
  parts.push(title.labels.length && el('div', { className: 'rows buttons' }, labelRows(title.labels)));
  if (!title.videos.length) {
    if (title.labels.length) return parts;
    parts.push(el('p', { className: 'buttons' }, title.reading ? "The LLM still has to look at a Chinese track in here." : 'Chinese is in place here.'),
      el('div', { className: 'buttons' }, !title.busy && go('Find subtitle', 'api/find', { title: title.id }, 'Searching. The subtitle you have stays until you choose another'),
        title.marks > 0 && go('Clean up', 'api/clean', { title: title.id }, 'Cleaned up. You can undo it in History')),
      title.marks > 0 && sub('It has adverts or the name of whoever made it inside. Clean up takes only those out'),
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
  return [el('h3', {}, 'Found one yourself?'), dropBox('Drop a subtitle here, or click to choose', FILES, sendFor(title.id)),
    (title.hd.links || []).length > 0 && el('p', { className: 'sub', style: 'margin-top:16px' }, `On SubHD (${title.hd.about}): `, title.hd.links.map((link, n) => [n > 0 && ', ', site(link.label, link.address, { key: link.address, title: link.title })])),
    title.offers.length > 0 && el('p', { className: 'sub', style: 'margin-top:16px' }, 'Your browser can download these from r3sub: ',
      title.offers.map((offer, n) => [n > 0 && ', ', offerLink(offer, offer.about)])),
    el('p', { className: 'sub', style: 'margin-top:16px' }, 'Search by hand on ', search('r3sub', title), ' or ', search('SubHD', title))];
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

// --- pieces for lists -------------------------------------------------------------------------
// A search in a page. The field stays the same element, so that typing isn't disturbed when the page is drawn again.
function searchField(key, label, placeholder) {
  const field = el('input', { type: 'search', className: 'find', placeholder, 'aria-label': label, autocomplete: 'off', spellcheck: false, key,
    oninput: () => { clearTimeout(typing); typing = setTimeout(() => refresh(true), 200); } });
  const box = el('label', { className: 'seek' }, field);
  box.insertAdjacentHTML('afterbegin', '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"/><path d="M12.7 12.7 17 17"/></svg>');
  return { box, words: () => field.value.trim(), clear: () => { field.value = ''; } };
}
const chevron = () => el('i', { className: 'tip' });
// --- the timing of what is there --------------------------------------------------------------
const CHECKING = ['Read', 'Listen', 'Completed'], CHECK_STAGES = { read: 0, listen: 1, all: 1 };
const checkWords = now => (now.state === 'done' ? 'Checked' : now.paused ? 'Reading videos is paused' : now.stage === 'all' ? `Listening to all of it, ${Math.round(now.percent)}%` : now.stage === 'listen' ? 'Listening to a few short pieces' : 'Reading the subtitle');

function checkJob(now) {
  const stop = () => button('Stop', does(async () => { await call('api/timing/stop', {}); return 'Stopped. What was found so far stays'; }), { key: 'stopcheck', className: 'same' });
  return { names: CHECKING, at: now.state === 'done' ? CHECKING.length : CHECK_STAGES[now.stage] || 0, percent: now.percent, act: now.state !== 'done' && stop(),
    ...(now.whole ? { name: `Whole library, ${Math.min(now.done + 1, now.total)} of ${now.total}`, about: `Now: ${now.name}` } : { name: now.name, about: checkWords(now) + (now.left > 0 ? ` · ${now.left} more after this` : '') }) };
}


// --- the library ------------------------------------------------------------------------------
// A list of titles on the left, and on the right what can be done with the one that was picked. In a narrow window one after the other.
const TABS = [['all', 'All'], ['todo', 'To do'], ['lost', 'Not found'], ['skipped', 'Skipped']];
const GROUPS = [['found', 'Needs review'], ['get', 'Manual download'], ['sound', 'Wrong sound'], ['new', 'Not searched'], ['extra', 'Extra tracks'], ['errors', 'Errors']];
const shelfLink = (tab, id) => `#/library/${tab}${id ? `/${id}` : ''}`;
const isGroup = tab => GROUPS.some(([key]) => key === tab);
const chosen = {}, wishes = {}, ticks = {}, asking = new Set();  // by title: the picked episodes, the ticks, and the changed tracks
const shelfSearch = searchField('shelfsearch', 'Search titles', 'Search titles');
const groupOf = (data, id) => { const { groups } = sorted(data); return (GROUPS.find(([key]) => key !== 'extra' && groups[key].includes(id)) || ['all'])[0]; };
const place = title => (title.film || title.episodes ? '' : title.count === title.total ? `All ${amount(title.total, 'episode')}` : `${title.count} of ${amount(title.total, 'episode')}`);
const searchFor = titles => call('api/search', { titles });

async function loadShelf(tab, id) {
  const [state, { titles }] = await Promise.all([call('api/state'), call('api/titles')]);
  state.extras = titles.filter(title => title.extra).map(title => title.id);
  const found = sorted(state);
  if (!isGroup(tab) && !['all', 'lost', 'skipped'].includes(tab)) [tab] = GROUPS.find(([key]) => key !== 'extra' && found.groups[key].length) || GROUPS[0];
  const whole = shelfList(tab, state, found, titles), words = shelfSearch.words().toLowerCase().split(/\s+/).filter(Boolean);
  if (kept && (kept.tab !== tab || (id ? Number(id) !== kept.id : !wide.matches))) kept = null;
  if (kept && kept.entry) {
    const there = whole.find(one => one.id === kept.id), one = there || { ...kept.entry };
    if (!there) whole.splice(Math.max(0, kept.at), 0, one);
    if (kept.done && !there) Object.assign(one, { about: kept.done, tone: 'gn' });
  }
  for (const one of whole) if (running.has(one.id)) Object.assign(one, { about: running.get(one.id), tone: 'bl' });
  const list = whole.filter(one => !wide.matches && id && one.id === Number(id) || words.every(word => `${one.name} ${one.about}`.toLowerCase().includes(word)));
  listNow = list;
  // one that is done leaves its list when another one is opened. Without a choice the first one is shown
  const asked = kept && kept.entry ? kept.id : whole.some(one => one.id === Number(id)) ? Number(id) : wide.matches && list.length ? list[0].id : -1;
  const title = asked > 0 ? await call(`api/steps?id=${asked}&paths=${encodeURIComponent(JSON.stringify([...(chosen[asked] || [])]))}`).catch(() => null) : null;
  return { tab, asked, state, list, title, narrowed: list.length < whole.length };
}

function shelfList(tab, data, found, titles) {
  const lists = { lost: found.lost.map(title => title.id), skipped: found.skipped.map(title => title.id), ...found.groups };
  const entries = new Map([...data.choose, ...data.hand.titles, ...data.missing].map(title => [title.id, title])), known = new Map(titles.map(title => [title.id, title]));
  const about = title => {
    const timing = tab === 'found' ? data.timings.filter(one => one.title === title.id) : [];
    if (timing.length) return timing.length > 1 ? `Timing of ${amount(timing.length, 'episode')}` : timingName(timing[0]) + (timing[0].name && ` in ${timing[0].name}`);
    if (tab === 'found' && data.adverts.some(one => one.title === title.id)) return 'Adverts or names inside';
    const entry = entries.get(title.id), whole = title.film ? title.version : amount(title.total, 'episode');
    if (tab === 'all') return title.skipped && title.bad ? 'Skipped' : !title.bad ? 'Clean' : title.film || title.bad === title.total && title.why ? title.why : `${amount(title.bad, 'episode')} to look at`;
    if (tab === 'found') return found.refused.includes(entry) ? 'Nothing fits' : !entry || !(entry.doubts || entry.why) ? 'Which Chinese is this?' : entry.film ? large(((entry.doubts || [])[0] || entry).why || entry.why) : (entry.doubts || []).length ? amount(entry.doubts.length, 'episode') : entry.why;
    if (tab === 'get') return entry && !entry.film ? amount(entry.count, 'episode') : entry ? amount((entry.offers || []).length + (entry.hd.links || []).length + (entry.hd.more || []).length, 'link') : whole;
    if (tab === 'sound') return title.film ? title.sound : `${title.sound} in ${amount(title.sounds, 'episode')}`;
    if (tab === 'new') return title.unsaved ? 'Built in, not saved yet' : whole;
    if (tab === 'extra') {
      const plan = data.trims.find(one => one.title === title.id && ['plan', 'run'].includes(one.state));
      return !plan ? whole : plan.state === 'run' ? 'Trimming' : plan.timed ? `${dayOf(plan.time)} ${plan.time}` : 'Up next';
    }
    if (tab === 'errors') return data.trims.some(one => one.state === 'stuck' && one.title === title.id) ? 'Not trimmed' : data.unread.some(one => one.title === title.id) ? "Can't be read" : data.wrongs.some(one => one.title === title.id && one.fix) ? 'Out of sync' : 'Went wrong';
    if (tab === 'lost') return entry.again > 0 ? `Next try ${when(entry.again)}` : place(entry) || whole;
    return whole;
  };
  const asks = title => title.bad > 0 && !title.skipped;  // what has an issue comes first
  const list = (tab === 'all' ? [...titles.filter(asks), ...titles.filter(title => !asks(title))] : titles.filter(title => lists[tab].includes(title.id))).map(title => ({ id: title.id, name: title.name, about: about(title), warn: tab === 'all' ? asks(title) : ['found', 'sound', 'errors'].includes(tab) }));
  if (tab === 'errors' && lists.errors.includes(0)) list.push({ id: 0, name: 'Library', about: 'Went wrong', warn: true });
  return list;
}

function drawShelf({ tab, asked, state, list, title, narrowed }, _, id) {
  const found = sorted(state), single = !wide.matches && Boolean(id) && asked >= 0, counts = { lost: found.lost.length, skipped: found.skipped.length };
  const heads2 = el('div', { className: 'filter' }, TABS.map(([key, name]) => el('a', { href: shelfLink(key), key: 'tab' + key, ...((isGroup(tab) ? 'todo' : tab) === key ? { 'aria-current': 'true' } : {}) }, name, key !== 'all' && el('small', {}, String(key === 'todo' ? found.action : counts[key])))));
  const groups = isGroup(tab) && el('div', { className: 'groups' }, GROUPS.map(([key, name]) => el('a', { href: shelfLink(key), key: 'group' + key, className: !found.groups[key].length ? 'nil' : key === 'extra' ? 'calm' : '', ...(tab === key ? { 'aria-current': 'true' } : {}) }, name, el('b', {}, String(found.groups[key].length)))));
  const right = asked === 0 ? el('section', { className: 'one' }, el('h2', {}, 'Library'), drawWrongs(state, 0)) : title ? drawOne(title, tab, state, found) : !list.length ? null : wide.matches && el('section', { className: 'one' }, sub('That title is gone.'));
  const none = narrowed ? 'No title like that.' : { all: 'Nothing in your library yet.', lost: 'Nothing here.', skipped: 'Nothing here. Titles you skip are not searched or counted any more.' }[tab] || 'Nothing to do here.';
  const files = drawFiles(state, found), planned = tab === 'extra' && drawPlanned(state.trims);
  return [heads2, !wide.matches && groups, el('div', { className: 'shelf' }, el('section', { className: 'shelfleft' }, el('h3', { className: 'first' }, 'Progress'), nowBox, !wide.matches && planned, el('div', { className: 'head' }, el('h3', {}, amount(list.length, 'title')), forAll(tab, state, found, list)), el('div', { className: 'seekers' }, hold(shelfSearch.box),
    ),
  el('div', { className: list.length > 1 ? 'titlebox many' : 'titlebox' }, el('div', { className: 'picks' }, list.length ? list.map(one => [el('a', { href: shelfLink(tab, one.id || '0'), key: 'pick' + one.id, ...(one.id === asked && wide.matches ? { 'aria-current': 'true' } : {}), ...(wide.matches ? {} : { className: single && one.id === asked ? 'unfolded' : '', 'aria-expanded': String(single && one.id === asked) }), onclick: event => {
    if (!wide.matches) { unfold(event, single && one.id === asked ? shelfLink(tab) : shelfLink(tab, one.id || '0'), single && one.id === asked); return; }
    for (const other of event.currentTarget.parentNode.children) other.removeAttribute('aria-current');
    event.currentTarget.setAttribute('aria-current', 'true');
  } }, el('div', {}, one.name, el('div', { className: `sub ${one.tone || (one.warn ? 'am' : '')}` }, one.about)), el('i', {})), single && one.id === asked && el('div', { className: 'inlist' }, right)]) : el('div', { className: 'sub none' }, none))),
  el('div', { className: 'anyfile' }, dropBox('Drop files here, or click to choose', ['The app finds out which title each file is for', FILES], dropAll, true)), files), wide.matches && el('div', { className: 'shelfright' }, groups, right, planned))];
}

// One button for the whole list, where that makes sense
function forAll(tab, state, found, list) {
  if (tab === 'all') return null;
  if (!list.length) return null;
  if (tab === 'sound') return button('Fix all', does(async tell => { const { videos, works } = await call('api/trim/first', {}); await ended(works, far => tell(`Fixing ${far}`)); return `The original sound is the default now in ${amount(videos, 'video')}. Nothing was removed`; }), { key: 'fixall', title: 'Only sets the original sound as default. Nothing is removed' });
  if (tab === 'errors') return state.wrongs.some(one => one.fix) && button('Fix all', does(async tell => { const { videos, works } = await call('api/timing/fixall', {}); await ended(works, far => tell(`Fixing ${far}`)); return `${amount(videos, 'subtitle')} fixed. You can undo it in History`; }), { key: 'fixsync', title: 'Corrects every subtitle that is out of sync, by the amount shown. You can undo it in History' });
  if (tab !== 'new') return null;
  const search = found.unsearched.map(title => title.id);
  return button(search.length ? 'Search all' : 'Save all', does(async () => {
    if (found.unsaved) await call('api/save', {});
    if (search.length) await searchFor(search);
    return search.length ? SEARCHING : 'Saving them next to the videos';
  }), { key: 'searchall' });
}

function drawOne(title, tab, data, found) {
  const { id } = title, entry = [...data.choose, ...data.hand.titles, ...data.missing].find(one => one.id === id), picks = chosen[id] = new Set([...(chosen[id] || [])].filter(path => title.episodes.some(one => one.path === path)));
  const lacking = title.episodes.some(one => !one.chinese), tone = one => (!one.why.length ? 'ok' : title.skipped ? '' : 'warn');
  const some = title.episodes.filter(one => picks.has(one.path));
  const leave = title.redo ? button('Keep what I have', does(async () => { await call('api/skip', { title: id }); return 'Nothing was changed'; }), { key: 'keep' + id }) : !title.skipped && skip(id);
  const more = tab !== 'all' && el('a', { className: 'button', href: shelfLink('all', id), key: 'more' + id, title: 'Trim tracks, find a subtitle and fix the timing' }, 'More tools');
  const here = (...names) => tab === 'all' || names.includes(tab);
  const boxes = [here('found') && drawTimings(id, data, some), here('found') && drawReview(title, entry, data, found), here('get') && entry && !title.skipped && drawLinks(title, entry, data, found), here('lost', 'skipped') && drawNothing(title, entry, found, tab), here('new') && found.groups.new.includes(id) && data.unsaved[id] > 0 && drawUnsaved(), here('errors') && drawWrongs(data, id, some)].flat().filter(Boolean);
  const mine = kept && kept.id === id && (kept.wrong || kept.done), top = tab !== 'all' || boxes.length > 0;  // under All it stands next to Start, unless it was about something above
  if (mine && top) boxes.unshift(drawOutcome(kept));
  return el('section', { className: 'one', 'data-title': id, 'data-tab': tab }, el('div', { className: 'headline' }, el('div', { className: 'grow' }, el('h2', {}, title.name), sub(title.version)), more, tab !== 'extra' && leave),
    !title.film && el('div', { className: 'eps' }, title.episodes.map(one => el('button', { type: 'button', key: 'ep' + one.path, className: `${tone(one)}${picks.has(one.path) ? ' pick' : ''}`, title: one.why.join('. ') || 'Clean', 'aria-pressed': String(picks.has(one.path)),
      onclick: () => { if (!picks.delete(one.path)) picks.add(one.path); delete ticks[id]; asking.delete(id); refresh(true); } }, one.short, el('span', { className: 'hide' }, one.why.length ? ' ' + one.why.join('. ') : ' clean')))),
    some.length > 0 && el('div', { className: 'whom' }, el('div', { className: 'grow' }, some.length === 1 ? [el('b', {}, some[0].short), sub(some[0].why.join(' · ') || 'Clean')] : el('b', {}, `${some.length} episodes`)), button('All episodes', () => { picks.clear(); delete ticks[id]; asking.delete(id); refresh(true); }, { className: 'plain', key: 'whole' + id })),
    title.film && title.episodes[0] && title.episodes[0].why.length > 1 && el('div', { className: 'whom' }, sub(title.episodes[0].why.join(' · '))),
    boxes, tab === 'all' || ONLY[tab] || tab === 'found' && (some.length ? some : title.episodes).some(one => one.adverts) ? drawSteps(title, tab, data, lacking, some, boxes.some(node => node.querySelector('.drop')), mine && !top) : null);
}

// What came of the last click
const drawOutcome = ({ done, text, wrong, about }) => el('div', { className: 'card asks' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, wrong ? el('div', { className: 'amber' }, large(wrong)) : text, sub(wrong ? about || 'You can try it again' : about)),
  !wrong && el('div', { className: 'bt' }, el('span', { className: 'ready' }, `\u2713 ${done}`), el('a', { className: 'button', href: '#/history', key: 'outcome' }, 'See in History'))));

// --- what is waiting for the user about a title, above the three steps
const card2 = (name, details, buttons, ...more) => el('div', { className: 'card asks' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, name, sub(details)), buttons), more);
const sendFor = id => async ([file]) => {
  if (!file) return;
  if (file.size > BIGGEST) { say('That file is too big for a subtitle'); return; }
  say('Uploading…');
  try {
    await call(`api/upload?title=${id}&name=${encodeURIComponent(file.name)}`, file);
    say('Checking your file against the video');
  } catch (error) { say(error instanceof TypeError ? "The app doesn't answer" : error.message); }
  refresh(true);
};
const dropFor = (title, text) => dropBox(`${text}, or click to choose`, FILES, title.film ? sendFor(title.id) : files => (files.length > 1 ? dropAll(files) : sendFor(title.id)(files)), !title.film);

// A file that is dropped on a title goes to the app right away, and waits there until the user presses Start
const lots = {};  // by title: [{name, size, at: how much is there, ref: what the app calls it, wrong, stop}]
function send(title, file, one) {  // fetch() can't tell how far it is
  return new Promise((good, bad) => {
    const request = new XMLHttpRequest();
    one.stop = () => request.abort();
    request.open('POST', `api/stage?title=${title}&name=${encodeURIComponent(file.name)}`);
    request.setRequestHeader('X-Scraper', '1');
    request.upload.onprogress = event => {
      one.at = event.lengthComputable ? Math.min(99, Math.round(100 * event.loaded / event.total)) : 0;
      for (const node of page.querySelectorAll('.filed .far')) if (node.dataset.far === one.key) node.textContent = `Uploading, ${one.at}%`;
    };
    request.onerror = () => bad(new Error("The app doesn't answer"));
    request.onabort = () => bad(new Error('Stopped'));
    request.onload = () => {
      let told = {};
      try { told = JSON.parse(request.responseText); } catch { /* no answer of the app */ }
      if (request.status === 200) good(told); else bad(new Error(told.error || `The app answered with error ${request.status}`));
    };
    request.send(file);
  });
}
const lose = one => { if (one.ref) call('api/unstage', { id: one.ref }).catch(() => {}); else if (one.stop) one.stop(); };
const collect = title => async files => {
  const lot = (title.film ? files.slice(0, 1) : files).map((file, n) => ({ file, name: file.name, size: file.size, at: 0, key: `${title.id} ${Date.now()} ${n}` }));
  if (!lot.length) return;
  (lots[title.id] || []).forEach(lose);
  lots[title.id] = lot;
  delete wishes[title.id];
  refresh(true);
  for (const one of lot) {
    if (!lots[title.id] || !lots[title.id].includes(one)) continue;  // taken out meanwhile
    try {
      if (one.size > BIGGEST) throw new Error('That file is too big for a subtitle');
      const [{ id }] = await Promise.all([send(title.id, one.file, one), pause(400)]);
      one.ref = id;
    } catch (error) { one.wrong = error.message; }
    delete one.file;
    if (!lots[title.id] || !lots[title.id].includes(one)) lose(one);
    refresh(true);
  }
};
function drawLot(id) {
  const out = one => () => { lose(one); lots[id] = lots[id].filter(other => other !== one); if (!lots[id].length) delete lots[id]; refresh(true); };
  return lots[id].map(one => {
    const far = el('div', { className: one.wrong ? 'sub am' : 'sub far' }, one.wrong || (one.ref ? `${bytes(one.size)}, ready` : `Uploading, ${one.at}%`));
    far.dataset.far = one.key;
    return el('div', { className: 'line filed' }, el('div', { className: 'grow' }, one.name, far), !one.ref && !one.wrong && el('i', { className: 'spin' }), button('Remove', out(one), { key: 'out' + one.key, 'aria-label': `Remove ${one.name}` }));
  });
}
// Wait until the app has checked these files and put them next to the videos
async function swapped(number, fresh) {
  for (;;) {
    const told = await call('api/swap?id=' + number);
    if (told.state === 'run' && told.paused) return 'It waits until you let the app read videos again';
    if (told.state === 'look') return "It isn't clear that your file fits, so have a look at it";
    if (told.state === 'done') return { done: fresh ? 'Added' : 'Replaced', text: told.count > 1 ? `${told.count} episodes have your subtitles now` : 'Your subtitle is in place', about: told.look ? `${amount(told.look, 'episode')} to look at` : '' };
    if (told.state !== 'run') throw Object.assign(new Error(told.text), { about: fresh ? '' : 'The subtitle you have stays' });
    await pause(1000);
  }
}

// Timing that the app doesn't correct by itself. moves: what the user chose for each part of a video
const moves = {}, sideOf = shift => (shift > 0 ? 'early' : 'late');
const timingName = one => (one.kind === 'inside' ? `Built-in Chinese is ${Math.abs(one.parts[0].shift).toFixed(1)} s ${sideOf(one.parts[0].shift)}` : one.heading);
const minutes = at => `${at >= 3600 ? `${Math.floor(at / 3600)}:${two(at / 60 % 60)}` : Math.floor(at / 60)}:${two(at % 60)}`;

function drawTimings(id, data, some) {
  const cards = data.timings.filter(one => one.title === id && (!some.length || some.some(other => other.path === one.path)));
  return [...cards.slice(0, 3).map(drawTiming), cards.length > 3 && el('p', { className: 'sub more3' }, `${amount(cards.length - 3, 'more episode')}, after these`)];
}

// Adverts, and names of whoever made the subtitle: episodes with the same ones together, and a tick for each line, so that nothing goes that the user hasn't seen
const spared = {};  // by title: the lines that stay
function advertSets(part) {
  const sets = new Map();
  for (const one of part) if (one.adverts) {
    const key = JSON.stringify(one.advert_lines.map(([, words]) => words));
    if (!sets.has(key)) sets.set(key, { key, lines: one.advert_lines, episodes: [] });
    sets.get(key).episodes.push(one);
  }
  return [...sets.values()];
}

function drawAdverts(sets, on, toggle, off) {
  return sets.map(set => el('div', { className: 'strays' }, set.episodes[0].short && el('div', { className: 'sub' }, set.episodes.length > 8 ? amount(set.episodes.length, 'episode') : set.episodes.map(one => one.short).join(', ')),
    set.lines.length ? [el('div', { className: 'track top' }, el('span', {}, 'Line'), el('span', {}, 'Remove')), set.lines.map(([at, words], n) => el('label', {}, el('time', {}, minutes(at)), el('span', {}, words.replace(/\{[^}]*\}/g, '').replace(/\n/g, ' / ')),
      el('input', { type: 'checkbox', checked: on(set, n), disabled: Boolean(off), key: `stray${set.key}${n}`, 'aria-label': `Remove ${words}`, onchange: event => toggle(set, n, event.target.checked) })))] : sub('It is an ASS file. Clean up saves it as SRT, which every player can show')));
}

function drawTiming(one) {
  const { path, kind, parts, candidate, ends } = one, key = kind + path, shifts = moves[key] || parts.map(part => part.shift), sum = shifts.reduce((all, shift) => all + Math.abs(shift), 0);
  const nudge = (n, number) => button(`${number > 0 ? '+' : '\u2212'}${Math.abs(number)}`, () => { moves[key] = shifts.map((shift, m) => (m === n ? Math.round((shift + number) * 100) / 100 : shift)); refresh(true); }, { key: `nudge${key}${n}${number}`, 'aria-label': `${Math.abs(number)} s ${number > 0 ? 'later' : 'earlier'}` });
  const much = n => el('span', { className: 'much', role: 'status' }, delayWords(shifts[n]));
  const at = when => (Math.abs(when) < 0.3 ? 'In sync' : `${Math.abs(when).toFixed(1)} s ${sideOf(when)}`);
  const drift = one.film && kind === 'breaks' && !candidate, fixable = !drift || one.alone;  // for a film another subtitle is better than moving this one in parts
  const about = { breaks: drift ? `${ends.length ? `${at(ends[0])} at the start, ${at(ends[1]).toLowerCase()} at the end. ` : ''}${one.alone ? 'r3sub has nothing better, so you can adjust it' : 'Probably made for another edition of the film'}` : 'The subtitle was made for another cut, so each part is off by its own amount', speed: ends.length ? `${at(ends[0])} at the start, ${at(ends[1]).toLowerCase()} at the end` : 'It drifts away from the voices',
    unsure: `The voices can't be told apart from music and noise. ${one.moved ? `It was ${one.moved} to go with the subtitle inside the video` : 'Nothing was changed'}`, inside: 'The app never moves what came with the video by itself' }[kind];
  const middle = kind === 'breaks' ? fixable && el('div', { className: 'parts' }, el('div', { className: 'slab top' }, el('span', {}, 'Part'), el('span', {}, 'Now'), el('span', {}, 'Move by')),
    parts.map((part, n) => el('div', { className: 'slab' }, el('span', {}, n ? `${minutes(part.from)} to ${n + 1 < parts.length ? minutes(part.to) : 'the end'}` : `Start to ${minutes(part.to)}`), el('span', { className: part.shift ? 'am' : 'gn' }, part.shift ? at(part.shift) : 'In sync'), el('div', { className: 'nudge' }, nudge(n, -0.1), much(n), nudge(n, 0.1)))))
    : kind === 'unsure' && el('div', { className: 'byhand' }, el('div', { className: 'grow' }, 'Adjust it yourself'), nudge(0, -1), nudge(0, -0.1), much(0), nudge(0, 0.1), nudge(0, 1));
  const act = (name, words, send, more = {}) => button(name, does(async () => { await send(); delete moves[key]; return words; }), { key: name + key, ...more });
  const done = { done: kind === 'speed' ? 'Fixed' : 'Moved', text: 'The subtitle has its new times', about: one.name }, main = { className: 'main' };
  const another = more => act('Find another', SEARCHING, () => call('api/begin', { title: one.title, paths: [path], find: true }), more);
  return el('div', { className: 'card asks' }, el('div', {}, timingName(one), sub(one.name, about), sub(one.from), one.unsure && el('div', { className: 'sub am' }, one.unsure)), middle, el('div', { className: 'start' }, el('div', { className: 'grow sub' }, candidate ? 'Nothing else was found that fits as it is' : kind === 'unsure' || !fixable ? '' : 'You can undo it in History'),
    candidate ? el('a', { className: 'button', href: titleLink(one.title), key: 'see' + key }, 'Preview') : kind !== 'inside' && fixable && another(),
    !candidate && act('Leave as is', { done: 'Left as it is', text: "The app won't ask about it again", about: one.name }, () => call('api/timing/leave', { path })),
    candidate ? act(kind === 'breaks' ? 'Adjust and add' : 'Fix and add', 'Saving it next to the video', () => call('api/use', { candidate, path, shifts: kind === 'breaks' ? shifts : [] }), main)
      : !fixable ? another(main) : kind === 'unsure' ? act('Adjust', done, () => call('api/delay', { path, shift: shifts[0] }), { ...main, disabled: Math.abs(sum) < 0.05 })
        : act(kind === 'breaks' ? 'Adjust' : kind === 'speed' ? 'Fix speed' : `Move ${delayWords(shifts[0])}`, done, () => call('api/timing/fix', { path, shifts: kind === 'breaks' ? shifts : [] }), main)));
}

function drawReview(title, entry, data, found) {
  const labels = data.labels.filter(one => one.title === title.id), refused = found.refused.includes(entry), doubts = ((entry && entry.doubts) || []).filter(one => !one.timing), waits = found.choose.includes(entry) || found.unsure.includes(entry) && doubts.length > 0;
  const why = refused ? [entry.note || 'Downloads were checked, and nothing fits'] : waits && (title.film ? [large((doubts[0] || entry).why || '')] : doubts.length ? [`${amount(doubts.length, 'episode')}: ${doubts.slice(0, 4).map(one => one.name).join(', ')}${doubts.length > 4 ? ` and ${doubts.length - 4} more` : ''}`] : [entry.why]);
  return [(refused || waits) && card2(refused ? 'Nothing fits' : title.redo ? 'Another subtitle' : 'Subtitle found', why, button('Review', () => { location.hash = titleLink(title.id); }, { className: 'main', key: 'review' + title.id }), el('div', { className: 'gap2' }, dropFor(title, 'Drop another subtitle here'))),
    labels.length > 0 && el('div', { className: 'rows asks' }, labelRows(labels))];
}

const episodeOf = (title, label) => { const number = /^E\d+$/.exec(label || ''), season = /, season (\d+)$/.exec(title.name); return number ? (title.name.endsWith(', specials') ? 'S00' : season ? `S${season[1].padStart(2, '0')}` : '') + label : ''; };
// How far a link is that the agent got. What the agent does can't be seen from here, so until a file comes in, the next stage only blinks.
const HANDED = ['Sent command', 'Received files', 'Compare', 'Added'], HANDED_AT = { wait: 1, late: 1, compare: 2, look: 2, problem: 2, added: 4 };
const comparedPart = data => (data.library.flatMap(library => library.now).find(job => job.kind === 'reference') || {}).percent || 45;
const comparing = data => page.querySelectorAll('.link .steps li:nth-child(3).doing').forEach(node => node.style.setProperty('--part', `${comparedPart(data)}%`));
const handedWords = (sent, helper) => (sent.state === 'late' ? el('div', { className: 'sub am' }, `Nothing received yet. Look in your chat with ${helper || 'your agent'}`)
  : ['look', 'problem'].includes(sent.state) && el('div', { className: sent.state === 'look' ? 'sub am' : 'sub wrong' }, large(sent.text)));
function drawLinks(title, entry, data, found) {
  const get = found.get.includes(entry), { other } = entry, { until, why } = data.hand, key = 'more' + title.id, helper = data.agent && data.agent.address && data.agent.name;
  if (!found.groups.get.includes(title.id)) return null;
  const r3 = (entry.offers || []).map(one => ({ ...one, site: 'r3sub' })), hd = (entry.hd.links || []).map(one => ({ ...one, site: 'SubHD', episode: episodeOf(title, one.label) })), rest = (entry.hd.more || []).map(one => ({ ...one, site: 'SubHD', episode: episodeOf(title, one.label) }));
  const first = r3.length ? r3.slice(0, 1) : hd, more = [...r3.slice(1), ...(r3.length ? hd : []), ...rest], group = made => made.group || 'a release without a group in its name';
  const taken = one => Object.values(data.sent).some(other => other.title === title.id && underWay(other) && (!one.episode || !other.episode || one.episode === other.episode));  // one at a time for an episode
  const line = one => {
    const sent = data.sent[one.address], done = sent && sent.state === 'added';
    return el('div', { className: 'link' }, el('span', { className: 'dim' }, one.episode || (title.film ? 'Movie' : 'Season')), el('span', { className: 'grow' }, one.title || one.about || one.label, sent && handedWords(sent, helper)), el('span', { className: 'dim' }, one.site),
      el('div', { className: 'bt' }, !done && site('Open', one.address, { className: 'button', key: 'open' + one.address, 'aria-label': `Open ${one.title || one.label} on ${one.site}` }),
        helper && !done && button(underWay(sent) ? 'Sent' : sent ? 'Send again' : `Send to ${helper}`, does(async () => { await call('api/agent/send', { title: title.id, link: one.address }); return `Sent to ${helper}`; }), { key: 'send' + one.address, disabled: taken(one) })),
      sent && steps(innerWidth <= 620 ? ['Sent', 'Received', ...HANDED.slice(2)] : HANDED, HANDED_AT[sent.state], sent.state === 'wait' ? 'soon' : underWay(sent) ? 'doing' : 'stuck', sent.state === 'compare' ? comparedPart(data) : 1));
  };
  const about = r3.length ? r3[0].about : entry.hd.about;
  return el('div', { className: 'card asks' },
    get && [el('div', {}, 'Manual download', sub(about)), until > 0 && r3.length > 0 && el('div', { className: 'line shut' }, el('div', { className: 'grow' }, sub(why, `Tries again by itself at ${when(until, true)}`)), tryNow()),
      el('div', { className: helper ? 'links two' : 'links', style: `--send:${helper ? helper.length + 8 : 0}ch` }, first.map(line), more.length > 0 && (opened.has(key) ? more.map(line) : null), more.length > 0 && el('div', { className: 'link' }, button(opened.has(key) ? 'Show fewer' : amount(more.length, 'other link'), () => { if (!opened.delete(key)) opened.add(key); refresh(true); }, { className: 'plain', key }))),
      dropFor(title, title.film ? 'Drop the file here' : 'Drop the files here')],
    other && el('div', { className: get ? 'line also2' : 'line' }, el('div', { className: 'grow', title: 'Other episodes of this season have Traditional Chinese inside the video. Search for these episodes in Sonarr (Interactive Search) and take the release named here. The app saves the Chinese after the import' }, get ? 'Or replace the video' : 'Replace the video',
      el('div', { className: 'sub' }, `You have ${other.now.map(group).join(' and ')}. With Chinese inside: `, other.good.flatMap((made, n) => [n > 0 && ' or ', el('b', {}, made.group)]), entry.episodes && ` · for ${entry.episodes}`)),
    other.link && site('Open in Sonarr', other.link, { className: 'button', key: 'sonarr' + title.id })));
}

function drawNothing(title, entry, found, tab) {
  const lost = found.lost.includes(entry), skipped = found.skipped.includes(entry);
  return (lost || skipped) && card2(lost ? 'Nothing found' : 'Skipped', [lost ? entry.note : `It is not searched or counted${tab === 'all' ? '. Tick Find subtitle to take it back' : ''}`, lost && entry.again > 0 && `Next try ${when(entry.again)}`],
    el('div', { className: 'bt' }, search('SubHD', { ...entry, ...title }, { className: 'button' }),
      tab !== 'all' && button(lost ? 'Search again' : 'Take back', does(async () => { await call('api/begin', { title: title.id, find: true }); return SEARCHING; }), { className: 'main', key: 'back' + title.id })), el('div', { className: 'gap2' }, dropFor(title, 'Drop a subtitle here')));
}

const drawUnsaved = () => card2('Built-in subtitle not saved yet', ['New imports are done by themselves'], button('Save', does(async () => { await call('api/save', {}); return 'Saving what is built in next to the videos'; }), { className: 'main', key: 'save' }));

function drawWrongs(data, id, some = []) {
  const stuck = data.trims.find(one => one.state === 'stuck' && one.title === id), wrongs = data.wrongs.filter(one => one.title === id && !one.fix), unread = data.unread.filter(one => one.title === id);
  const aside = button('Dismiss', does(() => call('api/dismiss', { title: id })), { key: 'aside' + id });
  const off = data.wrongs.filter(one => one.title === id && one.fix && (!some.length || some.some(other => other.path === one.fix)));
  const names = off.length > 4 ? '' : off.map(one => one.name).join(', '), [, by, way] = off.length === 1 && /, ([\d.]+ s) (early|late)$/.exec(off[0].text) || [];
  const each = path => does(async tell => {
    const fix = path.endsWith('fix');
    for (const [n, one] of off.entries()) {
      if (fix && off.length > 1) tell(`Fixing ${n + 1} of ${off.length}`);
      await call(path, { path: one.fix });
    }
    return !fix ? { done: 'Left as it is', text: "The app won't ask about it again", about: names } : { done: 'Fixed', text: by ? `In sync, moved ${by} ${way === 'early' ? 'later' : 'earlier'}` : off.length > 1 ? `${off.length} episodes are in sync now` : 'In sync', about: names };
  });
  return [off.length > 0 && el('div', { className: 'card asks' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, off.map(one => el('div', {}, one.text, sub(one.name)))), el('div', { className: 'bt' }, button('Leave as is', each('api/timing/leave'), { key: 'leave' + id }), button(off.length > 1 ? `Fix ${off.length} episodes` : 'Fix', each('api/timing/fix'), { className: 'main', key: 'fix' + id })))),
    stuck && card2(`Not trimmed${stuck.total > 1 ? ` (${amount(stuck.total, 'video')})` : ''}`, [large(stuck.note)], el('div', { className: 'bt' }, button('Dismiss', does(async () => { await call('api/trim/cancel', { title: id }); return 'Taken off the list'; }), { key: 'giveup' + id }), button('Try again', does(async () => { await call('api/trim/move', { title: id, at: '' }); return 'It starts as soon as nothing else is being trimmed'; }), { className: 'main', key: 'again' + id }))),
    unread.length > 0 && el('div', { className: 'card asks' }, unread.map(one => el('div', {}, `Can't be read: ${one.name}`, sub(one.why)))),
    wrongs.length > 0 && el('div', { className: 'card asks' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, wrongs.slice(0, 8).map(one => el('div', {}, large(one.text), sub(one.name, when(one.at, true)))), wrongs.length > 8 && sub(`and ${wrongs.length - 8} more`)), aside))];
}

// --- the three steps
// Where the Chinese is from: the same for all, or how many of each
const ORIGINS = { extracted: 'extracted', r3sub: 'from r3sub', upload: 'manual upload', there: 'already there' };
function originOf(part) {
  const counted = Object.keys(ORIGINS).map(key => [key, part.filter(one => one.origin === key).length]).filter(([, count]) => count);
  return !counted.length ? '' : ` (${counted.length === 1 ? ORIGINS[counted[0][0]] : counted.map(([key, count]) => `${count} ${ORIGINS[key]}${key === 'upload' && count > 1 ? 's' : ''}`).join(', ')})`;
}
const ONLY = { sound: 'trim', extra: 'trim', new: 'find' }, SEARCHING = 'Searching. You can follow it under Progress';  // the one step that a tab is for
const delayWords = shift => (Math.abs(shift) < 0.05 ? '0.0 s' : `${Math.abs(shift).toFixed(1)} s ${shift > 0 ? 'later' : 'earlier'}`);

function drawSteps(title, tab, data, lacking, some, dropped, outcome) {
  const { id } = title, only = ONLY[tab];
  if (only === 'find' && (!lacking || data.unsaved[id])) return null;
  const review = tab === 'found';  // there it is only about what has adverts, so that is ticked at first
  const lot = only !== 'trim' && lots[id], loading = lot && lot.some(one => !one.ref && !one.wrong), ready = lot && !loading && lot.some(one => one.ref);
  const wish = lot ? { find: false, fix: false, shift: 0, clean: false } : only ? { find: only === 'find' && (wishes[id] || {}).find !== false, fix: false, shift: 0, clean: false } : { find: false, fix: false, shift: 0, ...wishes[id], ...(review ? { fix: false, shift: 0 } : {}) }, part = some.length ? some : title.episodes, files = part.filter(one => one.file);
  const set = change => { wishes[id] = { ...wish, ...change }; asking.delete(id); refresh(true); }, busy = title.busy;
  const tick = (name, details, tone, key, off, onchange) => el('label', { className: 'step' }, el('div', { className: 'grow' }, name, el('div', { className: `sub ${tone}` }, details)), el('input', { type: 'checkbox', checked: key === 'clean' ? cleaning : wish[key], disabled: Boolean(off || lot), key: key + id, 'aria-label': name, onchange }));
  // 1. tracks
  const tracks = only === 'find' || review ? { count: 0, gone: [], add: [], videos: 0 } : tracksOf(title, tab === 'extra'), { plan } = tracks, unfold = 'tracks' + id, first = title.tracks && title.tracks.first, open = only === 'trim' || opened.has(unfold) !== Boolean(first);  // what is wrong is unfolded at first
  const trimWords = !title.tracks ? 'Only for .mkv videos' : first ? `${first} is set as default` : title.tracks.count ? 'Extra subtitles or sound tracks present' : 'Nothing to trim';
  const trimRow = el('div', { className: 'step fold' + (open && title.tracks ? ' un' : ''), ...(title.tracks && !only ? { role: 'button', tabIndex: 0, 'aria-expanded': String(open), key: unfold, onclick: () => { if (!opened.delete(unfold)) opened.add(unfold); refresh(true); }, onkeydown: event => { if (['Enter', ' '].includes(event.key)) { event.preventDefault(); event.currentTarget.click(); } } } : {}) },
    el('div', { className: 'grow' }, 'Trim tracks', el('div', { className: `sub ${first ? 'am' : title.tracks && !title.tracks.count ? 'gn' : ''}` }, trimWords)), plan ? tracks.state : tracks.count > 0 && el('span', { className: 'dim' }, tracks.short), title.tracks && !only && chevron());
  // 2. subtitle
  const missing = part.filter(one => !one.chinese).length, all = !missing, findWords = busy ? 'Searching' : all ? `Traditional Chinese${originOf(part)}${part.every(one => one.english) ? ', English' : ''}` : title.film || missing === part.length ? 'No Chinese subtitle' : `No Chinese subtitle in ${amount(missing, 'episode')}`;
  const sets = only ? [] : advertSets(part), stays = spared[id] = spared[id] || new Set(), nameOf = (set, n) => `${n} ${set.key}`, every = sets.flatMap(set => set.lines.map((_, n) => nameOf(set, n)));
  const cleaning = sets.length > 0 && !lot && !wish.find && (wish.clean === undefined ? review : wish.clean), picked = every.filter(name => !stays.has(name)).length;
  const toggle = (set, n, on) => {
    if (!cleaning) every.forEach(name => stays.add(name));
    if (on) stays.delete(nameOf(set, n)); else stays.add(nameOf(set, n));
    decide(every.some(name => !stays.has(name)));
  };
  const decide = on => { if (!on) stays.clear(); set({ clean: on, find: false }); };
  const tidy = sets.length > 0 && [tick('Clean up', 'Adverts or names inside', 'am', 'clean', false, event => { stays.clear(); set({ clean: event.target.checked, find: false }); }), el('div', { className: 'under' }, drawAdverts(sets, (set, n) => cleaning && !stays.has(nameOf(set, n)), toggle, lot))];
  // what can be done with the subtitle stands below it. One at a time: cleaning one that is about to be replaced makes no sense
  const upload = !dropped && [el('div', { className: 'step' }, el('div', { className: 'grow' }, all ? 'Upload to replace' : 'Upload your own', el('div', { className: 'sub' }, lot ? (all ? 'Takes the place of the one you have' : 'Is checked before it is added') : ['Find one yourself on ', search('r3sub', title), ' or ', search('SubHD', title)]))),
    el('div', { className: 'under' }, lot ? drawLot(id) : dropBox(`Drop ${title.film ? 'a subtitle' : 'subtitles'} here, or click to choose`, FILES, collect(title), !title.film))];
  const subtitle = only !== 'trim' && [el('div', { className: 'step' }, el('div', { className: 'grow' }, all ? 'Subtitle found' : 'Find subtitle', el('div', { className: `sub ${busy || title.skipped && missing ? '' : missing ? 'am' : 'gn'}` }, findWords))),
    el('div', { className: 'nest' }, tidy, tick(all ? 'Search again' : 'Search', `On r3sub and SubHD${all ? '. The one you have stays until you choose another' : ''}`, '', 'find', busy, event => set({ find: event.target.checked, clean: false, shift: 0 })), upload)];
  // 3. timing
  const count = (...names) => files.filter(one => names.includes(one.timing.state)).length, asks = count('off', 'breaks', 'speed', 'unsure', 'inside'), failed = count('failed'), fine = count('ok', 'fixed', 'left'), own = count('own'), rest = files.length - asks - failed - fine - own;
  const [timeWords, timeTone] = !files.length ? (missing ? ['Done with the search', ''] : ['The Chinese is inside the video', 'gn']) : count('now', 'waiting') ? ['Checking', '']
    : files.length === 1 ? [files[0].timing.state === 'off' ? `Out of sync, ${files[0].timing.words}` : files[0].timing.words || 'Not checked yet', asks || failed ? 'am' : rest ? '' : 'gn']
      : asks ? [`${fine ? `${fine} in sync, ` : ''}${asks} ${asks === 1 ? 'waits' : 'wait'} for your choice above`, 'am'] : failed ? [`${amount(failed, 'episode')} couldn't be checked`, 'am']
        : rest ? [fine || own ? `${rest} of ${files.length} not checked yet` : 'Not checked yet', ''] : [!own ? 'In sync' : fine ? `${fine} in sync, ${own} came with the video` : 'Came with the video', 'gn'];
  const by = number => button(`${number > 0 ? '+' : '\u2212'}${Math.abs(number)}`, () => set({ shift: Math.max(-600, Math.min(600, Math.round((wish.shift + number) * 10) / 10)), fix: false, find: false }), { key: 'by' + number, disabled: Boolean(lot), 'aria-label': `${Math.abs(number)} s ${number > 0 ? 'later' : 'earlier'}` });
  const mover = files.length > 0 && el('div', { className: 'byhand' }, el('div', { className: 'grow' }, 'Or adjust it yourself'), by(-1), by(-0.1), el('span', { className: 'much', role: 'status' }, delayWords(wish.shift)), by(0.1), by(1));
  // and the button that does it
  const trims = !plan && tracks.count > 0, find = wish.find && !busy, fix = wish.fix && files.length > 0, paths = some.map(one => one.path), clean = cleaning, any = lot ? ready : trims || find || fix || clean || wish.shift;
  const begin = (at, words) => does(async tell => {
    const long = trims || find || fix, name = lot ? 'Adding' : clean ? 'Cleaning up' : 'Moving';
    if (!long) tell(name);
    const files = lot ? lot.filter(one => one.ref).map(one => ({ id: one.ref, name: one.name })) : [], { works, swap } = await call('api/begin', { files, title: id, paths, gone: trims ? tracks.gone : [], add: trims ? tracks.add : [], at, find, fix, clean, keep: clean ? Object.fromEntries(sets.flatMap(set => set.episodes.map(one => [one.path, set.lines.map((_, n) => n).filter(n => stays.has(nameOf(set, n)))]))) : {}, shift: wish.shift });
    const came = swap && !trims && await swapped(swap, missing > 0);
    if (lot && lots[id] === lot) delete lots[id];
    if (came) { asking.delete(id); delete ticks[id]; return came; }
    await ended(works, !long && !(clean && wish.shift) && (far => tell(`${name} ${far}`)));
    asking.delete(id); delete ticks[id]; delete wishes[id]; delete spared[id];
    return long ? words : { done: clean ? 'Cleaned up' : 'Moved', text: [clean && (every.length ? `${amount(picked, 'line')} taken out` : 'Saved as SRT'), wish.shift !== 0 && `Moved ${delayWords(wish.shift)}`].filter(Boolean).join('. ') };
  });
  const told = [lot && (loading ? 'Wait until your file is uploaded' : !ready ? 'Choose another file' : all ? 'Checks your file and puts it in place of the old one' : 'Checks your file and adds it'), clean && every.length > 0 && `Removes ${picked < every.length ? `${picked} of ` : ''}${amount(every.length, 'line')}`, trims && `${title.film ? '' : `${amount(tracks.videos, 'episode')}, `}about ${title.tracks.minutes} min`, wish.shift !== 0 && `Moves ${files.length > 1 ? `${files.length} Chinese subtitles` : 'the Chinese subtitle'} ${delayWords(wish.shift)}`, fix && (files.every(one => one.timing.state === 'own') ? 'It is only measured. If it is off, you decide' : 'What is off is corrected right away'), find && 'Searches for a subtitle'].filter(Boolean);
  const last = outcome && (kept.wrong ? el('div', { className: 'grow sub am' }, large(kept.wrong)) : kept.done && !any && el('div', { className: 'grow sub gn' }, `\u2713 ${kept.done}. You can undo it in History`));
  const foot = asking.has(id) && trims ? el('div', { className: 'start' }, el('div', { className: 'grow sub' }, `${tracks.work} ${tracks.add.length ? 'in' : 'from'} ${tracks.videos > 1 ? 'each of ' : ''}${amount(tracks.videos, 'video')}. About ${title.tracks.minutes} min, can't be undone`),
    button('Back', () => { asking.delete(id); refresh(true); }, { key: 'askback' }), button('Start now', begin('', 'Started. You can follow it under Progress'), { key: 'asknow' }),
    el('span', { className: 'later' }, timePicker(title.trim_at, 'askat', at => call('api/settings', { trim_at: at })), button('Schedule', event => begin(title.trim_at, `Trimming is planned: ${dayOf(title.trim_at).toLowerCase()} at ${title.trim_at}`)(event), { className: 'main', key: 'asklater' })))
    : el('div', { className: 'start' }, last || el('div', { className: 'grow sub' }, any || lot ? told.join('. ') : plan ? '' : 'Nothing picked'), button(only === 'find' ? 'Search' : 'Start', trims ? () => { asking.add(id); refresh(true); } : begin('', 'Started. You can follow it under Progress'), { className: 'main', key: 'start' + id, disabled: !any }));
  if (review) {
    if (cleaning) foot.insertBefore(button('Leave as is', does(async () => { await call('api/clean/leave', { title: id, paths }); delete wishes[id]; delete spared[id]; return { done: 'Left as it is', text: "The app won't ask about it again" }; }), { key: 'keepads' + id }), foot.lastChild);
    return [el('div', { className: 'card steps3' }, subtitle), foot];
  }
  if (only === 'trim') return [el('div', { className: 'card steps3' }, trimRow, title.tracks && tracks.list), foot];
  if (only) return [el('div', { className: 'card steps3' }, subtitle), foot];
  return [el('div', { className: 'card steps3' }, trimRow, open && title.tracks && tracks.list,
    subtitle,
    tick('Fix timing automatically', timeWords, timeTone, 'fix', !files.length || count('now', 'waiting') > 0, event => set({ fix: event.target.checked, shift: 0 })), mover), foot];
}

// The tracks of a title: the list with its ticks, and what goes if the user starts now. extra: what isn't needed is unticked already
function tracksOf(title, extra) {
  const { id, tracks: about } = title;
  if (!about) return { count: 0, gone: [], add: [], videos: 0 };
  const changes = ticks[id] || {}, all = about.tracks || [], { plan } = about, auto = Boolean(extra || about.first), off = track => (track.key in changes ? changes[track.key] : auto && track.off) && !track.fixed;
  const gone = all.filter(off), left = all.filter(track => track.kind === 'sound' && !off(track)), beside = about.external || [], adds = beside.filter(one => changes[`add ${one.key}`]);
  const sum = reckon(about, gone.map(track => track.key), adds.map(one => one.key)), work = trimWork(adds.length, sum.most, sum.even), count = sum.most + adds.length;
  const set = change => { ticks[id] = change; asking.delete(id); refresh(true); };
  const line = track => {
    const last = track.kind === 'sound' && left.length === 1 && left[0] === track, name = track.kind === 'sound' ? track.name : [track.name, track.more].filter(Boolean).join(' ');
    const more = [track.kind === 'sound' && track.more, track.fixed || last && 'the last sound'].filter(Boolean).join(' · ');
    return el('label', { className: 'track' }, el('span', {}, name, more && el('small', {}, more)),
      el('input', { type: 'checkbox', checked: !off(track), disabled: Boolean(plan || track.fixed || last), key: `tick${id}${track.key}`, 'aria-label': `Keep ${name}`, onchange: event => set({ ...changes, [track.key]: !event.target.checked }) }));
  };
  // an English file that goes inside takes the place of the track with sound descriptions
  const sdh = 'subtitle: English (SDH)', add = (one, on) => { const { [sdh]: _, ...rest } = changes; set({ ...(one.key === 'en' ? rest : changes), [`add ${one.key}`]: on, ...(one.key === 'en' && on && all.some(track => track.key === sdh) ? { [sdh]: true } : {}) }); };
  const outside = one => el('label', { className: 'track', title: 'A file next to the video. Tick it to put it into the video as well' }, el('span', {}, one.name, tag('External')),
    el('input', { type: 'checkbox', checked: Boolean(changes[`add ${one.key}`]), disabled: Boolean(plan), key: `tick${id}add${one.key}`, 'aria-label': `Put ${one.name} into the video`, onchange: event => add(one, event.target.checked) }));
  const heading = name => el('div', { className: 'track top' }, el('span', {}, name), el('span', {}, 'Keep'));
  // subtitles that nobody asked for are only listed on request
  const sounds = all.filter(track => track.kind === 'sound'), stay = all.filter(track => track.kind === 'subtitle' && !track.off), others = all.filter(track => track.kind === 'subtitle' && track.off);
  const kept = others.filter(track => !off(track)).length, unfold = `others${id}`, listed = opened.has(unfold), spare = all.filter(track => track.off && !track.fixed);
  const rest = others.length > 0 && [el('div', { className: 'track rest' }, el('span', {}, kept === others.length ? `${others.length} other${kept === 1 ? '' : 's'} will be kept` : `${kept ? `${others.length - kept} of ${others.length}` : others.length} other${others.length === 1 ? '' : 's'} will be removed`),
    button(listed ? 'Hide' : 'Show', () => { if (!opened.delete(unfold)) opened.add(unfold); refresh(true); }, { className: 'plain', key: unfold, 'aria-label': `${listed ? 'Hide' : 'Show'} the other subtitles` })), listed && others.map(line)];
  const state = plan && (plan.state === 'run' ? tag('Running', 'blue') : plan.state === 'done' ? tag('Trimmed', 'ok') : plan.state === 'stuck' ? tag('Not trimmed', 'bad') : tag(plan.timed ? `${dayOf(plan.time)} ${plan.time}` : 'Up next'));
  const foot = plan ? el('div', { className: 'foot' }, sub(plan.state === 'plan' ? `Planned: ${trimWork(plan.add, plan.count, plan.even).toLowerCase()}. Cancel to change the list` : plan.state === 'run' ? `Running: ${trimWork(plan.add, plan.count, plan.even).toLowerCase()}` : plan.state === 'stuck' ? large(plan.note) : 'Done'),
    plan.state === 'stuck' && startTrim(plan, 'Try again'), plan.state === 'plan' && plan.timed && [moveTrim(plan), startTrim(plan)], plan.state !== 'done' && cancelTrim(plan))
    : (Object.keys(changes).length > 0 || spare.some(track => !off(track)) || about.first) && el('div', { className: 'foot' }, sub(about.unsure ? "The original language isn't known" : ''), Object.keys(changes).length > 0 && button('Reset', () => set({}), { className: 'plain', key: 'reset' + id }),
      spare.some(track => !off(track)) && button('Untick extra tracks', () => set({ ...changes, ...Object.fromEntries(spare.map(track => [track.key, true])) }), { key: 'untick' + id }),
      about.first && button(`Only make ${about.next} the default`, does(async () => { await call('api/trim/first', { title: id, paths: [...(chosen[id] || [])] }); return { done: 'Fixed', text: `${about.next} is the default now` }; }), { key: 'first' + id }));
  return { plan, state, count, work, short: work.replace(/^Remove/, 'Removes').replace(/^Add/, 'Adds').replace(' and remove ', ' and removes '), videos: sum.videos, gone: gone.map(track => track.key), add: adds.map(one => one.key),
    list: el('div', { className: 'inner' }, el('div', { className: 'halves' }, sounds.length > 0 && el('div', {}, heading('Sound'), sounds.map(line)), beside.length + stay.length + others.length > 0 && el('div', {}, heading('Subtitles'), beside.map(outside), stay.map(line), rest)), foot) };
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
    ...data.reading.map(name => row(name, '', [`Has a Chinese track without a clear label. The LLM can't look at it now (${(AI_STATES[data.ai] || [data.ai])[0].toLowerCase()}), so it is tried again later`], tag('Waiting', 'warn'))),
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
// A long job, so it says what it will do and asks first
function drawCheckAll({ check, counts }) {
  const ask = on => () => { if (on) opened.add('checkall'); else opened.delete('checkall'); refresh(true); }, name = 'Check all timing', all = amount(counts.added, 'subtitle');
  if (check && check.whole) return row(name, '', [`Checking ${Math.min(check.done + 1, check.total)} of ${check.total}`], button('Stop', does(async () => { await call('api/timing/stop', {}); return 'Stopped. What was found so far stays'; }), { key: 'checkstop' }));
  if (!opened.has('checkall')) return row(name, '', ['Not needed for new subtitles, as each one is checked when it is added. Leaves out what came with the videos'], button('Check', ask(true), { key: 'checkall', disabled: !counts.added }));
  return row(name, '', [`It listens to ${all}, which can take a few hours. What is off is corrected right away, and you can undo it in History`], el('div', { className: 'bt' }, button('Cancel', ask(false), { key: 'checkno' }),
    button(`Check ${all}`, does(async () => { opened.delete('checkall'); const { videos } = await call('api/timing/check', {}); return `Checking ${amount(videos, 'subtitle')}. You can follow it under Progress`; }), { className: 'main', key: 'checkyes' })));
}

function drawSettings(data) {
  const { options } = data, change = given => call('api/settings', given).then(() => refresh(true), error => say(error.message));
  const setting = (name, details, field) => el('label', { className: 'line' }, el('div', { className: 'grow' }, name, sub(details)), field);
  const check = (name, checked, given) => el('input', { type: 'checkbox', checked, key: name, onchange: event => change(given(event.target.checked)) });
  const select = (name, value, choices, given) => el('select', { key: name, onchange: event => change(given(event.target.value)) },
    choices.map(([key, text]) => el('option', { value: key, selected: key === value }, text)));
  const links = el('div', { className: 'before' }, button('Show the link', async () => {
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
        setting('When something is found', [ai.state === 'off' && options.approve === 'ai' && 'No LLM is connected yet, so the app asks you'],
          select('approve', options.approve, [['ai', 'Let the LLM decide'], ['timing', 'Use it if timing matches'], ['me', 'Ask me first']], value => ({ approve: value }))),
        setting('Preferred type', [], select('prefer', options.prefer, [['sup', 'PGS, then SRT'], ['srt', 'SRT, then PGS']], value => ({ prefer: value })))),
      el('h3', {}, 'Where to search'),
      el('div', { className: 'rows' },
        setting('r3sub', ['Searched by the app, one page every 5 seconds. When r3sub only lets browsers download, you get a direct link to the best match'], check('r3sub', options.r3sub, on => ({ r3sub: on }))),
        setting('SubHD', ['Searched when r3sub has nothing good. The site only lets people download, so you get a link to the best match, and the app does the rest with the file'], check('subhd', options.subhd, on => ({ subhd: on }))))),
    part('half', el('h3', {}, 'Connected apps'),
      el('div', { className: 'rows' },
        app('LLM', 'Checks that the words of a subtitle are right', tag(...(AI_STATES[ai.state] || [ai.state, 'bad'])), () => drawAI(ai)),
        app('Sonarr', 'Tells the original language of a show', serviceTag(sonarr), () => drawSonarr(sonarr, 'Sonarr')),
        app('Radarr', 'Tells the original language of a movie', serviceTag(radarr), () => drawSonarr(radarr, 'Radarr')),
        app('Plex', 'Shows new subtitles and trimmed videos right away', plexTag(plex), () => drawPlex(plex, data.counts.videos)),
        app('Jellyfin', 'Shows new subtitles and trimmed videos right away', playerTag(jellyfin), () => drawPlayer(jellyfin, data.counts.videos, 'Jellyfin')),
        data.agent && app('Agent', 'Gets a link for a manual download at the press of a button', tag(...(AGENT_STATES[data.agent.state] || [data.agent.state, 'bad'])), () => drawAgent(data.agent)),
        app('FlareSolverr', "Gets past r3sub's browser check", tag(...(SOLVER_STATES[solver.state] || [solver.state, 'bad'])), () => drawSolver(solver)),
        app('Link for Sonarr and Radarr', 'Tells the app about a new video right away', null, () => box(el('div', { className: 'sub' }, 'Without this, new videos are found once a day at 05:20. Add the link under Settings, Connect, Webhook, with only "On File Import" and "On File Upgrade" ticked'), links))),
      el('h3', {}, 'Library'),
      el('div', { className: 'rows' }, row('Look for new videos', '', ['Also done by itself every day at 05:20'], button('Look now', does(async () => { await call('api/scan', {}); return 'Looking'; }))), drawCheckAll(data),
        setting('Fix unclear Chinese labels in the video', ['Changes only the label, never picture, sound or subtitles. Files that a torrent still uses wait until it\'s gone'], check('fix', options.fix_labels, on => ({ fix_labels: on }))))))];
}

// --- connected apps ----------------------------------------------------------------------------
// All look the same: what it is connected to and one button, or the fields to fill in.
const drafts = {}, changing = new Set();  // what was typed but not saved yet, and the apps whose fields are open although they work
const box = (...kids) => el('div', { className: 'box' }, kids), host = address => address.replace(/^https?:\/\//, '');
const said = (text, details, ...buttons) => el('div', { className: 'ln' }, el('div', { className: 'grow' }, text, details && sub(details)), buttons.flat().some(Boolean) && el('div', { className: 'bt' }, buttons));

// fields: [[part, label, placeholder, a list to choose from]]. save: sends what was typed, and returns [whether it works now, what to say]
function drawApp(name, saved, { works, title, details, fields, help, question = 'Where do I find these?', save, back, under }) {
  const small = name.toLowerCase(), now = { ...saved, key: '', ...drafts[name] }, type = (part, value) => { drafts[name] = { ...drafts[name], [part]: value }; };
  if (works && !changing.has(name)) return box(said(title, details, button('Change', () => { changing.add(name); refresh(true); }, { key: 'change' + small, 'aria-label': `Change ${name}` })));
  const leave = () => { changing.delete(name); delete drafts[name]; }, how = small + 'how';
  const field = ([part, label, placeholder, list]) => el('label', { className: list === 'long' ? 'fd long' : 'fd' }, el('span', {}, label), list === 'long'
    ? el('textarea', { value: now[part], rows: 7, spellcheck: false, 'aria-label': `${label} of ${name}`, key: small + part, oninput: event => type(part, event.target.value) }) : list
    ? el('select', { key: small + part, onchange: event => type(part, event.target.value) }, list.map(value => el('option', { value, selected: value === now[part] }, value)))
    : el('input', { type: part === 'key' ? 'password' : 'text', value: now[part], placeholder, autocomplete: 'off', spellcheck: false, 'aria-label': `${label} of ${name}`, key: small + part, oninput: event => type(part, event.target.value) }));
  return box(details && !works && el('div', { className: 'sub before' }, details), fields.map(field), under, opened.has(how) && el('ul', { className: 'sub help' }, help.map(one => el('li', {}, one))),
    el('div', { className: 'ln end' }, el('div', { className: 'grow' }, button(question, () => { if (!opened.delete(how)) opened.add(how); refresh(true); }, { className: 'plain', key: how, 'aria-expanded': String(opened.has(how)) })),
      el('div', { className: 'bt' }, (works || back) && button('Cancel', () => { leave(); if (back) back(); refresh(true); }, { key: 'cancel' + small }), button('Save and test', does(async () => {
        const [good, words] = await save({ ...saved, key: '', ...drafts[name] });
        if (good) leave(); else delete drafts[name];
        return words;
      }), { key: 'save' + small, className: 'main' }))));
}
const outcome = (state, states) => `Saved, but: ${(states[state] || [state])[0].toLowerCase()}`;

const PLAYER_STATES = { connected: ['Connected', 'ok'], 'no key': ['Not used', ''], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] };
const playerTag = player => tag(...(player.state === 'connected' && player.found === 0 ? ['No videos found', 'warn'] : player.state === 'no key' && player.address ? ['Without a key', 'warn'] : PLAYER_STATES[player.state] || [player.state, 'bad']));
const serviceStates = service => ({ ...PLAYER_STATES, 'no key': service.address ? ['Without a key', 'warn'] : ['Not used', ''] });
const serviceTag = service => tag(...(serviceStates(service)[service.state] || [service.state, 'bad']));
const SOLVER_STATES = { connected: ['Connected', 'ok'], off: ['Not used', ''], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'], 'something else answers': ["That isn't FlareSolverr", 'bad'] };

const has = (found, videos) => (found === null ? '' : found === videos ? `All ${videos} of your videos` : found ? `${found} of your ${amount(videos, 'video')}` : 'None of your videos');
const FOLDER = name => `Media folder: how ${name} names the folder with your movies and tv, such as /data/media. Leave it empty, and the app finds it by comparing file names`;
const KEYS = { Jellyfin: ['Address: what you open Jellyfin with, such as http://192.0.2.10:8096', 'API key: make one in Jellyfin under Dashboard, API Keys', FOLDER('Jellyfin')],
  Plex: ['Address: usually http://, the address of your server, and :32400', 'Token: in Plex Web, open any film, then ⋯, Get Info, View XML. The address of that page ends with X-Plex-Token=, and what follows is the token', FOLDER('Plex')] };
const drawPlayer = (player, videos, name, more) => drawApp(name, { address: player.address, folder: player.folder }, {
  works: player.state === 'connected' && player.found !== 0, title: host(player.address), details: player.state === 'connected' && player.found === 0 ? `${name} answers, but none of your videos was found there. Empty the media folder and save, and the app looks for it` : has(player.found, videos),
  fields: [['address', 'Address', `http://…:${name === 'Plex' ? 32400 : 8096}`], ['key', name === 'Plex' ? 'Token' : 'API key', player.key ? 'Saved' : ''], ['folder', 'Media folder', 'Found by itself']], help: KEYS[name], ...more,
  save: async given => {
    const { state, found } = await call('api/' + name.toLowerCase(), given);
    return [state === 'connected' && found > 0, state === 'no key' ? 'Saved' : state !== 'connected' ? outcome(state, PLAYER_STATES) : found ? `${name} is connected, and your videos were found` : `${name} is connected, but your videos were not found there`];
  } });

// Plex tells the app its address and a token once the user has allowed that on Plex's own page
const plexTag = plex => (plex.signing ? { waiting: tag('Waiting', 'blue'), looking: tag('Looking', 'blue'), choose: tag('Choose a server', 'warn'), failed: tag('Not connected', 'bad') }[plex.signing.state] : playerTag(plex));
function drawPlex(plex, videos) {
  const { signing } = plex, self = opened.has('plexself');
  const cancel = (text = 'Cancel') => button(text, does(async () => { await call('api/plex/cancel', {}); }), { key: 'plexcancel' });
  // a link to the app itself, which sends the new tab on to Plex. A tab that is opened empty first is often blocked
  const start = text => el('a', { className: 'button main', href: 'plex/signin', target: '_blank', rel: 'noopener', key: 'plexsign', onclick: () => { for (const wait of [700, 2000]) setTimeout(() => refresh(true), wait); } }, text);
  const more = el('div', { className: 'also' }, button('Enter address and token instead', () => { opened.add('plexself'); refresh(true); }, { className: 'plain', key: 'plexself' }));
  const leave = plex.key && button('Disconnect', does(async () => { await call('api/plex/leave', {}); return 'Plex is disconnected'; }), { key: 'plexleave' });
  if (signing && signing.state === 'waiting') return box(said("Allow the app on Plex's page", 'Then come back. It goes on by itself', cancel()), el('div', { className: 'also' }, el('a', { href: signing.link, target: '_blank', rel: 'noopener noreferrer', key: 'plexagain' }, 'Open the page again')));
  if (signing && signing.state === 'looking') return box(said('Looking for your videos', 'This can take a minute', cancel()));
  if (signing && signing.state === 'choose') return box(said('Which server plays these videos?', '', cancel()), signing.servers.map(one => el('div', { className: 'also' }, said(one.name, one.there ? has(one.found, videos) : "Can't be reached from here",
    one.there && button('Use', does(async () => { await call('api/plex/choose', { id: one.id }); return `${one.name} is connected`; }), { key: 'plexuse' + one.id, className: 'same', 'aria-label': `Use ${one.name}` })))));
  if (signing) return box(said(signing.why, '', cancel('Close'), start('Try again')));
  if (plex.state === 'connected' && plex.found !== 0) { opened.delete('plexself'); return box(said(plex.name || host(plex.address), has(plex.found, videos) + (plex.found && plex.found < videos && plex.asked ? `. Plex is asked to look for the other ${videos - plex.found}` : ''), leave)); }
  if (self) return drawPlayer(plex, videos, 'Plex', { back: () => opened.delete('plexself') });
  if (plex.state === 'checking') return box(said('Checking the connection', '', leave));
  return box(said(plex.state === 'connected' ? 'None of your videos is on this server' : plex.key ? `${plex.name || host(plex.address)} ${plex.state === 'key refused' ? 'no longer lets the app in' : "can't be reached"}` : 'Allow the app in your Plex account', plex.key ? (plex.state === 'key refused' ? 'Sign in again to allow it' : 'It may be off for a moment. If its address changed, sign in again to find the new one') : "On Plex's own page. The app never sees your password", leave, start('Sign in with Plex')), more);
}

const drawSonarr = (service, name) => {
  const shows = name === 'Sonarr', word = shows ? 'show' : 'movie';
  return drawApp(name, { address: service.address }, { works: service.state === 'connected', title: host(service.address), details: service.state === 'connected' && amount(service.shows, word),
    fields: [['address', 'Address', `http://…:${shows ? 8989 : 7878}`], ['key', 'API key', service.key ? 'Saved' : '']],
    help: [`Address: what you open ${name} with`, `API key: in ${name} under Settings, General`, `The app only reads which language a ${word} was made in${shows ? ', and the page of a show for a link' : ''}. It never downloads or changes anything there`],
    save: async given => {
      const { state, shows: count } = await call('api/' + name.toLowerCase(), given);
      return [state === 'connected', state === 'connected' ? `${name} is connected, with ${amount(count, word)}` : state === 'no key' ? 'Saved' : outcome(state, serviceStates(service))];
    } });
};

const drawSolver = solver => drawApp('FlareSolverr', { address: solver.address }, { works: solver.state === 'connected', title: host(solver.address), details: '', fields: [['address', 'Address', 'http://…:8191']], question: 'What is this?',
  help: ["r3sub sometimes only lets browsers in. FlareSolverr is a small app that opens the page for this one, so you don't have to download yourself", 'It has to use the same internet connection as this app', 'Leave the address empty to go without'],
  save: async ({ address }) => {
    const { state } = await call('api/solver', { address });
    return [state === 'connected', { connected: 'FlareSolverr is connected', off: 'Saved. The app goes without FlareSolverr' }[state] || outcome(state, SOLVER_STATES)];
  } });

const AGENT_STATES = { connected: ['Connected', 'ok'], off: ['Not used', ''], checking: ['Checking', ''], 'key refused': ['Secret refused', 'bad'], 'unknown address': ['Unknown address', 'bad'], 'not reachable': ['Not reachable', 'bad'] };
const drawAgent = agent => drawApp('Agent', { name: agent.name, address: agent.address, prompt: agent.prompt }, { works: agent.state === 'connected', title: agent.name, details: agent.state === 'connected' && host(agent.address),
  fields: [['name', 'Name', 'What the button says'], ['address', 'Address', 'http://…:8644/webhooks/subtitles'], ['key', 'Secret', agent.key ? 'Saved' : 'Only if it needs one'], ['prompt', 'Prompt', '', 'long']], question: 'What do I need?',
  under: el('div', { className: 'vars' }, 'You can use', ['{title}', '{episodes}', '{downloadlink}', '{version}'].map(name => el('code', {}, name))),
  help: ['An agent of your own that can be started through a webhook. Each link that you have to download by hand then gets a button that sends it there', 'It gets JSON with event_type "subtitles", your prompt, and title, episodes, downloadlink and version. The test has event_type "test"',
    'With a secret, the header X-Webhook-Signature-V2 has the HMAC-SHA256 of the time in X-Webhook-Timestamp, a dot and the body', 'The app only sends the link. What your agent does with it is up to you. Leave the address empty to go without'],
  save: async given => {
    const { state, name } = await call('api/agent', given);
    return [state === 'connected', { connected: `${name} is connected`, off: 'Saved. The app goes without an agent' }[state] || outcome(state, AGENT_STATES)];
  } });

function drawAI(ai) {
  const typed = drafts.LLM || {}, listed = ai.models.length > 0 && (typed.address === undefined || typed.address === ai.address);
  return drawApp('LLM', { address: ai.address, model: ai.model }, { works: ai.state === 'connected', title: host(ai.address), details: [ai.model, ai.took > 0 && `read a test picture in ${ai.took} s`].filter(Boolean).join(', '),
    fields: [['address', 'Address', 'http://…:8000/v1'], ['model', 'Model', 'The first one it has', listed && [...new Set([typed.model || ai.model, ...ai.models])].filter(Boolean)], ['key', 'Key', ai.key ? 'Saved' : 'Only if it needs one']], question: 'What do I need?',
    help: ['Any OpenAI-compatible API with a model that can see pictures, also one on your own computer', 'It reads picture subtitles, and checks that a download says the same as the video. Only a few subtitle lines are sent there', 'Without it, the app asks you'],
    save: async given => {
      const { state } = await call('api/ai', given);
      return [state === 'connected', { connected: 'The LLM can read subtitles', off: 'Saved. The app asks you instead' }[state] || outcome(state, AI_STATES)];
    } });
}

addEventListener('hashchange', open);
document.addEventListener('visibilitychange', () => { if (!document.hidden && !views[route()[0]].once) refresh(); });
setInterval(keepUp, 2000);
keepUp();
open();
