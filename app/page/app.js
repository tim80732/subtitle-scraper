'use strict';
// Asks the app how things are every few seconds, and draws the page again when something changed.
// Names and texts from websites and files are only ever added as text, never as HTML.
const page = document.querySelector('#page'), lost = document.querySelector('#lost'), note = document.querySelector('#note');
let shown = '', timer = 0, noteTimer = 0, showAll = false;
const opened = new Set(), picked = {}, episodes = {}, looks = {}, labelled = {}, answers = new Map();
const BIGGEST = 200 * 1024 * 1024;
let draft = null;  // what was typed in the settings of the AI but not saved yet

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
const film = data => el('div', { className: 'film' }, el('h2', {}, data.name), data.version && tag(data.version));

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
  choose: { load: id => call(id ? 'api/title?id=' + id : 'api/state'), draw: (data, id) => (id ? drawTitle(data) : drawChoices(data)) },
  label: {
    load: path => call(`api/label?path=${encodeURIComponent(path)}&turn=${(labelled[path] = labelled[path] || { turn: 0, answers: {} }).turn}`),
    draw: drawLabel, once: 'Reading a few lines from the video…',
  },
  history: { load: () => call('api/history'), draw: drawHistory },
  settings: {
    load: () => call('api/state'), draw: drawSettings,
    matters: data => [data.options, data.jellyfin, data.ai],
  },
};

function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  return [views[name] ? name : 'home', rest.filter(Boolean)];
}

async function refresh(force) {
  clearTimeout(timer);
  const at = location.hash, [name, rest] = route(), view = views[name];
  try {
    const data = await view.load(...rest);
    if (at !== location.hash) return;
    lost.hidden = true;
    const now = at + JSON.stringify(view.matters ? view.matters(data) : data, (key, value) => (key === 'percent' ? undefined : value));
    if (force === true || now !== shown) {
      shown = now;
      draw(view.draw(data, ...rest));
    }
    if (rest.length && data.name) document.title = `${data.name} · Subtitle Scraper`;
    if (data.counts) {
      document.title = (data.counts.choose ? `(${data.counts.choose}) ` : '') + 'Subtitle Scraper' + (data.name && ` · ${data.name}`);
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
  const [name] = route();
  for (const link of document.querySelectorAll('nav a')) {
    if (link.dataset.page === (name === 'label' ? 'choose' : name)) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  shown = '';
  page.replaceChildren(el('p', { className: 'sub' }, views[name].once || 'Loading…'));
  scrollTo(0, 0);
  refresh();
}

// --- overview ---------------------------------------------------------------------------------
function row(name, link, details, ...rest) {
  const words = link ? el('a', { className: 'name', href: link, key: link + name }, name) : el('div', { className: 'name' }, name);
  return el('div', { className: 'line wrap' }, el('div', { className: 'grow' }, words, sub(details)), rest);
}
const rows = (list, empty) => el('div', { className: 'rows' }, list.length ? list : el('div', { className: 'sub' }, empty));
const titleLink = id => '#/choose/' + id;

function drawHome(data) {
  const { counts } = data, tile = (name, number, more) => el('div', { className: 'tile' }, el('div', { className: 'sub' }, name), el('b', {}, number), sub(more));
  const unsaved = data.library.reduce((sum, library) => sum + library.unsaved, 0);
  return [
    el('div', { className: 'tiles' }, tile('Chinese files', counts.zh, `of ${amount(counts.videos, 'video')}`),
      tile('English files', counts.en, `of ${amount(counts.videos, 'video')}`), tile('Need your choice', counts.choose, 'films or seasons')),
    el('h3', {}, 'Working on now'), drawWork(data),
    el('h3', {}, 'Need your choice'), rows(choiceRows(data), counts.videos ? 'Nothing right now.' : 'Getting to know your library first.'),
    (data.hand.titles.length > 0 || data.hand.dropped.length > 0) && drawHand(data),
    unsaved && [el('h3', {}, 'Ready to be saved from the video'), rows([row(
      amount(unsaved, 'video'), '', ['Has a built-in subtitle without a file next to it. New imports are done by themselves'],
      button('Save them', does(async () => { await call('api/save', {}); return 'Added to the work list'; }), { key: 'save' }))])],
    data.missing.length && drawMissing(data),
    data.unread.length && [el('h3', {}, "Can't be read"), rows(data.unread.map(video => row(video.name, '', [video.why])))],
    el('h3', {}, 'Recently finished'), rows(data.events.map(event => row(event.name, event.title && titleLink(event.title), [event.text, when(event.at)],
      tag({ ok: 'Checked', warn: 'Partly done', bad: 'Problem' }[event.tone], event.tone))), 'Nothing yet.'),
  ];
}

function drawWork(data) {
  const cards = [], card = (name, details, act, bar) => cards.push(el('div', { className: 'card' }, el('div', { className: 'line' },
    el('div', { className: 'grow' }, el('div', { className: 'name' }, name), sub(details)), act), bar));
  const pause = on => button(on ? 'Pause' : 'Resume', does(() => call('api/pause', { on })), { key: 'pause' });
  for (const library of data.library) {
    if (!library.working) { card('The library is not being worked on', ['Restart the container if this stays'], tag('Problem', 'bad')); continue; }
    const more = library.waiting && `${library.waiting} more waiting`;
    for (const job of library.now) {
      const slow = job.worker === 'slow', bar = el('div', { className: 'track', key: job.worker }, el('div'));
      card((job.worker !== 'scan' && job.name) || 'Library', [slow && library.paused ? 'paused' : job.what, slow && more], slow && pause(!library.paused), bar);
    }
    if (!library.now.some(job => job.worker === 'slow')) {
      if (library.paused) card(library.stopped || 'Paused', [more], pause(false));
      else if (more && !library.now.length) card('Library', [more]);
    }
  }
  const { working, waiting, quiet } = data.search, queued = waiting - (working ? 1 : 0);
  if (working) card(working.name, [working.what, queued > 0 && `${queued} more waiting`],
    working.kind === 'online' && button('Stop', does(async () => { await call('api/stop', {}); return 'Search stopped'; })));
  else if (quiet && waiting) card(quiet.why, [`Tries again by itself at ${when(quiet.until, true)}`, amount(waiting, 'title') + ' waiting'],
    tryNow());
  else if (waiting) card('Searching online', [amount(waiting, 'title') + ' waiting']);
  return cards.length ? el('div', {}, cards) : rows([], 'Nothing right now. New imports are picked up by themselves.');
}

const tryNow = () => button('Try now', does(() => call('api/resume', {})), { key: 'trynow' });
const offerLink = (offer, text, props) => site(text, offer.address, { key: offer.address, title: offer.title, ...props });

function drawHand(data) {  // what the app can't download, but the user's own browser can
  const few = 10, { titles, dropped, until, why } = data.hand, list = opened.has('hand') ? titles : titles.slice(0, few);
  const blocked = until > 0 && titles.some(title => title.offers.length);
  return [
    el('h3', {}, 'Download these yourself'),
    titles.length > 0 && el('div', { className: 'line intro' }, el('div', { className: 'grow' }, sub(blocked ? [why, `Tries again by itself at ${when(until, true)}`]
      : data.search.quiet ? "r3sub doesn't let the app in right now, but it may let your browser in" : 'The app found nothing that fits. Other sites may have it'),
    sub('Open a page, download the subtitle, and drop the file below as it is')), blocked && tryNow()),
    titles.length > 0 && el('div', { className: 'rows hand' }, list.map(drawByHand)),
    titles.length > few && el('div', { className: 'line' }, button(opened.has('hand') ? 'Show fewer' : `Show all ${titles.length}`,
      () => { if (!opened.delete('hand')) opened.add('hand'); refresh(true); }, { className: 'plain', key: 'morehand' })),
    dropBox('Drop all your downloads here, or click to choose', 'Several at once is fine. zip, rar, 7z, sup, srt or ass', dropAll, true),
    dropped.length > 0 && [el('h3', {}, 'Just dropped'), el('div', { className: 'rows' }, dropped.map(one => drawDropped(one, data)))],
  ];
}

function drawByHand(title) {
  const [best, ...more] = title.offers, open = 'offers' + title.id, big = { className: 'button' };
  return el('div', { className: 'line wrap' },
    el('div', { className: 'grow' }, el('a', { className: 'name', href: titleLink(title.id), key: 'hand' + title.id }, title.name),
      sub(title.version, !title.film && `${title.count} of ${amount(title.total, 'episode')}`, !best && title.state === 'none' && title.note),
      best && el('div', { className: 'sub' }, 'Also search ', search('SubHD', title), ', ', search('Zimuku', title)),
      more.length > 0 && el('details', { open: opened.has(open), ontoggle: event => { if (event.target.open) opened.add(open); else opened.delete(open); } },
        el('summary', { key: open }, `${amount(more.length, 'other')} on r3sub`), more.map(offer => el('div', { className: 'sub' }, offerLink(offer, offer.about), ' ', offer.title)))),
    best ? [el('div', { className: 'sub' }, best.about), offerLink(best, 'Open on r3sub', { ...big, 'aria-label': `Open ${title.name} on r3sub` })]
      : [title.state !== 'none' && search('r3sub', title, big), search('SubHD', title, big), search('Zimuku', title, big)]);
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

function choiceRows(data) {
  return [
    ...data.choose.map(title => row(title.name, titleLink(title.id), [title.version, title.why],
      title.busy ? tag('Searching') : title.found ? tag(`${title.found} found`, 'warn') : tag('Nothing found yet'),
      button('Choose', () => { location.hash = titleLink(title.id); }, { key: 'choose' + title.id }))),
    ...labelRows(data.labels),
  ];
}
const labelRows = videos => videos.map(video => row(video.name, '',
  [video.ask === 'taiwan' ? 'Has several Traditional tracks. Which one is Taiwanese?' : "Has a Chinese track that doesn't say which Chinese it is"], tag('Check label', 'warn'),
  button('Look', () => { location.hash = `#/label/${encodeURIComponent(video.path)}`; }, { key: 'label' + video.path })));

function drawMissing(data) {
  const few = 8, open = data.missing.filter(title => title.state !== 'skipped' && !title.busy), list = showAll ? data.missing : data.missing.slice(0, few);
  const start = titles => call('api/search', { titles: titles.map(title => title.id) });
  const all = does(async () => {
    if (!confirm(`Search r3sub for ${amount(open.length, 'title')}?\n\nThis can take hours, because it asks the site for one page at a time. Some videos have to be read in full to compare the timing. You can stop at any time.`)) return null;
    await start(open);
    return 'Searching. What it finds shows up under "Need your choice"';
  });
  return [
    el('div', { className: 'head' }, el('h3', {}, 'No good Chinese yet'), data.options.r3sub && open.length > 1 && button(`Search all ${open.length}`, all, { key: 'all' })),
    el('div', { className: 'rows' }, list.map(title => row(title.name, titleLink(title.id),
      [title.version, !title.film && `${title.count} of ${amount(title.total, 'episode')}`, title.note],
      title.busy ? tag('Waiting') : title.state === 'skipped' && tag('Skipped'),
      !title.busy && data.options.r3sub && button(title.note ? 'Search again' : 'Search', does(() => start([title])), { key: 'search' + title.id }))),
    data.missing.length > few && el('div', { className: 'line' }, button(showAll ? 'Show fewer' : `Show all ${data.missing.length}`,
      () => { showAll = !showAll; refresh(true); }, { className: 'plain', key: 'more' }))),
  ];
}

// --- choosing ---------------------------------------------------------------------------------
const drawChoices = data => [el('h2', {}, 'Choose'), el('div', { className: 'sub' }, 'These videos need a decision from you.'), el('p', {}, '\u00a0'),
  rows(choiceRows(data), 'Nothing right now. To give a video another subtitle, open it from the Overview page.')];

function drawTitle(title) {
  const usable = title.candidates.find(candidate => candidate.usable) || title.candidates[0];
  const chosen = title.candidates.find(candidate => candidate.id === picked[title.id]) || usable;
  const what = title.film ? 'video' : 'season', problems = title.videos.filter(video => video.problem);
  const missing = title.videos.length - problems.length;
  const compared = title.compared.length && `timing compared with ${title.compared.map(name => (name === 'English' ? 'the built-in English' : name)).join(' and ')}`;
  const go = (text, address, given, message) => button(text, does(async () => { await call(address, given); return message; }));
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
      el('div', { className: 'buttons' }, go('Look for a different one', 'api/redo', { title: title.id }, 'Searching. The subtitle you have stays until you choose another')));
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

  if (chosen) parts.push(drawPreview(title, chosen));
  parts.push(el('div', { className: 'buttons' },
    chosen && el('button', {
      type: 'button', className: 'main', key: 'use', disabled: !chosen.usable || title.state === 'saving',
      onclick: does(async () => { await call('api/use', { candidate: chosen.id }); return 'Saving it next to the video'; }),
    }, title.film ? 'Use this one' : `Use for ${amount(chosen.usable, 'episode')}`),
    !title.busy && go(title.searched ? 'Look for more' : 'Search r3sub', 'api/search', { titles: [title.id] }, 'Searching'),
    title.state !== 'skipped' && go(title.redo ? 'Keep what I have' : `Skip this ${what}`, 'api/skip', { title: title.id }, title.redo ? 'Nothing was changed' : 'Skipped')));
  if (chosen && !chosen.usable) parts.push(sub("This one doesn't seem to fit your version. Choose another, or look at the lines above and use it anyway."));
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

function drawPreview(title, candidate) {
  const good = one => ['fits', 'unsure'].includes(one.verdict), number = one => one.name.split(' ').pop();
  const episode = candidate.episodes.find(one => one.path === episodes[title.id]) || candidate.episodes.find(good) || candidate.episodes[0];
  const which = `candidate=${candidate.id}&path=${encodeURIComponent(episode.path)}`;
  const look = looks[which] = looks[which] || { checks: false, turn: 0, open: new Set() };
  const box = el('div', { className: 'card' });
  const choose = !title.film && el('select', { 'aria-label': 'Episode', key: 'episode', onchange: event => { episodes[title.id] = event.target.value; refresh(true); } },
    candidate.episodes.map(one => el('option', { value: one.path, selected: one === episode }, number(one) + (good(one) ? '' : ", doesn't fit"))));
  const tab = (text, checks) => button(text, () => { look.checks = checks; show(); }, { 'aria-pressed': String(look.checks === checks) });
  const failed = error => el('p', { className: 'sub' }, error instanceof TypeError ? "The app doesn't answer" : error.message);

  function show() {
    const inside = el('div', {}, el('p', { className: 'sub' }, look.checks ? 'Comparing again…' : 'Reading these lines from the video…'));
    const wanted = [look.checks, look.turn].join();
    fill(box, [el('div', { className: 'tabs' }, tab('Lines', false), tab('All checks', true)), inside, !good(episode) && useAnyway()]);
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
    const name = title.film ? '' : ` for ${number(episode)}`;
    return el('div', { className: 'anyway' }, sub([episode.jump ? `The timing jumps at about ${episode.jump}` : "The timing doesn't match what is said",
      episode.points && `${episode.good} of ${episode.points} checks match`]),
    el('div', { className: 'buttons' }, button('Use anyway' + name, does(async () => {
      await call('api/use', { candidate: candidate.id, path: episode.path });
      return 'Saving it next to the video';
    }), { key: 'anyway', disabled: title.state === 'saving' })));
  }

  show();
  return [el('div', { className: 'head' }, el('h3', {}, 'Preview'), choose), box];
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
    title.offers.length > 0 && el('p', { className: 'sub', style: 'margin-top:16px' }, 'Your browser can download these from r3sub: ',
      title.offers.map((offer, n) => [n > 0 && ', ', offerLink(offer, offer.about)])),
    el('p', { className: 'sub', style: 'margin-top:16px' }, 'Search by hand on ', search('r3sub', title), ', ', search('SubHD', title), ' or ', search('Zimuku', title))];
}

// --- which Chinese is this? -------------------------------------------------------------------
function drawLabel(data, path) {
  const { tracks, question } = data, look = labelled[path], taiwan = question === 'taiwan', given = look.answers, home = () => { location.hash = '#/'; };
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
    ...data.added.map(entry => [entry.at, () => row(entry.name, '', ['Chinese added', entry.source, when(entry.at)], tag(entry.state === 'done' ? 'Added' : 'Undone', entry.state === 'done' ? 'ok' : ''),
      entry.state === 'done' && button('Undo', does(async () => { await call('api/remove', { path: entry.path, placed: entry.id }); return 'Taken back. What was there before is in place again'; }), { key: 'remove' + entry.id }))]),
    ...data.events.map(event => [event.at, () => row(event.name, event.title && titleLink(event.title), [event.text, when(event.at)],
      tag({ ok: 'Saved', warn: 'Partly done', bad: 'Problem' }[event.tone], event.tone === 'ok' ? '' : event.tone))]),
  ].sort((a, b) => b[0] - a[0]).slice(0, 150).map(([, make]) => make());
  return [waiting.length > 0 && [el('h3', { style: 'margin-top:0' }, 'Waiting'), rows(waiting)],
    el('h3', waiting.length ? {} : { style: 'margin-top:0' }, 'Done'), rows(finished, 'Nothing yet.')];
}

// --- settings ---------------------------------------------------------------------------------
const keyField = el('input', { type: 'password', autocomplete: 'off', placeholder: 'Paste the key here', key: 'keyfield', 'aria-label': 'Jellyfin API key' });

function drawSettings(data) {
  const { options } = data, change = given => call('api/settings', given).then(() => refresh(true), error => say(error.message));
  const setting = (name, details, field) => el('label', { className: 'line' }, el('div', { className: 'grow' }, name, sub(details)), field);
  const check = (name, checked, given) => el('input', { type: 'checkbox', checked, key: name, onchange: event => change(given(event.target.checked)) });
  const select = (name, value, choices, given) => el('select', { key: name, onchange: event => change(given(event.target.value)) },
    choices.map(([key, text]) => el('option', { value: key, selected: key === value }, text)));
  const connection = { connected: ['Connected', 'ok'], 'no key': ['Needs a key', 'warn'], 'key refused': ['Key refused', 'bad'], checking: ['Checking', ''], 'not reachable': ['Not reachable', 'bad'] }[data.jellyfin];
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
      setting('Search online when Chinese is missing', ['Again after 1, 3, 7 and 14 days if nothing was found'], check('search_new', options.search_new, on => ({ search_new: on }))),
      setting('When something is found', [data.ai.state === 'off' && options.approve === 'ai' && 'No AI is connected yet, so the app asks you'],
        select('approve', options.approve, [['ai', 'Let the AI decide'], ['timing', 'Use it if timing matches'], ['me', 'Ask me first']], value => ({ approve: value }))),
      setting('Preferred type', [], select('prefer', options.prefer, [['sup', 'PGS, then SRT'], ['srt', 'SRT, then PGS']], value => ({ prefer: value })))),
    el('h3', {}, 'Where to search'),
    el('div', { className: 'rows' },
      setting('r3sub', ['Searched by the app, one page every 5 seconds. When r3sub only lets browsers download, you get a direct link to the best match'], check('r3sub', options.r3sub, on => ({ r3sub: on }))),
      row('SubHD and Zimuku', '', ['Both only let browsers in, so you search and download there. The app does the rest with the file'], tag('By hand'))),
    el('h3', {}, 'AI'), drawAI(data.ai),
    el('h3', {}, 'Track labels'),
    el('div', { className: 'rows' }, setting('Fix unclear Chinese labels in the video',
      ['Changes only the label, never picture, sound or subtitles. Files that a torrent still uses wait until it\'s gone'], check('fix', options.fix_labels, on => ({ fix_labels: on })))),
    el('h3', {}, 'Library'),
    el('div', { className: 'rows' }, row('Look for new videos', '', ['Also done by itself every day at 05:20'], button('Look now', does(async () => { await call('api/scan', {}); return 'Looking'; })))),
    el('h3', {}, 'Jellyfin'),
    el('div', { className: 'rows' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, 'Shows a new subtitle without a library scan',
      sub('Make a key in Jellyfin under Dashboard, API Keys. It stays on the server and is never shown again'),
      el('div', { className: 'field' }, keyField, button('Save', does(async () => {
        const { jellyfin } = await call('api/key', { key: keyField.value });
        keyField.value = '';
        return { connected: 'Jellyfin is connected', 'key refused': 'Jellyfin refused this key' }[jellyfin] || "Saved, but Jellyfin can't be reached";
      }), { key: 'savekey' }))), tag(...connection))),
    el('h3', {}, 'Radarr and Sonarr'),
    el('div', { className: 'rows' }, el('div', { className: 'line' }, el('div', { className: 'grow' }, 'Tells the app about a new video right away',
      sub('Without this, new videos are found once a day at 05:20. Add the link under Settings, Connect, Webhook, with only "On File Import" and "On File Upgrade" ticked'), links))),
  ];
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
document.addEventListener('visibilitychange', () => { if (!document.hidden && !views[route()[0]].once) refresh(); });
open();
