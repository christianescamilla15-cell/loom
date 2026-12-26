// The page is the world. It keeps what was paid and the disk, and it can turn the computer off at any moment.
import { WORDS } from './words.mjs';

const lang = new URLSearchParams(location.search).get('lang') === 'en' || (!location.search.includes('lang=') && !navigator.language.startsWith('es')) ? 'en' : 'es';
const say = WORDS[lang];
const $ = (selector, from = document) => from.querySelector(selector);
const PACE = Number(new URLSearchParams(location.search).get('pace') ?? 0.7); // Half of what each step takes, in seconds.
const STEPS = Object.keys(say.steps);
const LANES = ['loom', 'script'];
const money = (amount) => amount.toLocaleString('en-US');

const make = (tag, text, attributes = {}) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
};

let computer, awake, world, view, disk, start, armed, questions, answered, ended;

function clean() {
  world = { loom: { model: 0, payment: 0, email: 0 }, script: { model: 0, payment: 0, email: 0 } };
  view = Object.fromEntries(LANES.map((lane) => [lane, Object.fromEntries(STEPS.map((s) => [s, { state: 'pending', times: 0 }]))]));
  questions = { loom: null, script: null };
  ended = { loom: null, script: false };
  [disk, start, armed, answered] = [null, 0, false, 0];
}

function turnOn() {
  computer = new Worker('./worker.mjs', { type: 'module' });
  awake = false;
  return new Promise((ready) => {
    computer.onmessage = ({ data: [what, ...rest] }) => {
      if (what === 'ready') ready();
      else if (what === 'broken') $('#status').textContent = say.status.broken;
      else heard[what]?.(...rest);
      if (what !== 'disk') draw();
      if (armed && LANES.every((lane) => world[lane].payment > armed[lane])) cut();
    };
    computer.onerror = () => { $('#status').textContent = say.status.broken; };
  });
}

// Everything that arrives from the computer. What it didn't get to say before going off never happened for the page.
const heard = {
  awake() { awake = true; },
  disk(bytes) { disk = bytes; },
  did(lane, what) { world[lane][what] += 1; },
  doing(lane, step) { view[lane][step].state = 'doing'; },
  ran(lane, step) { view[lane][step].times += 1; },
  done(lane, step) { view[lane][step].state = 'done'; },
  asking(lane, shown) { questions.script = { step: 'approve', shown: JSON.parse(shown) }; view.script.approve.state = 'asking'; },
  ended() { ended.script = true; },
  loom(look, waiting) {
    const [run, [asked]] = [JSON.parse(look), JSON.parse(waiting)];
    for (const step of STEPS) if (view.loom[step].state !== 'doing' || run.steps[step].state !== 'running') view.loom[step].state = run.steps[step].state;
    questions.loom = asked ? { ...asked, doubt: asked.state === 'unknown' } : null;
    if (run.state !== 'running') ended.loom = run.state;
  },
};

async function play() {
  await poweredOn;
  $('#status').textContent = start ? say.status.back(start) : say.status.running;
  computer.postMessage({ start, pace: PACE, disk, scriptToo: !ended.script });
}

let poweredOn = null;
async function cut() {
  computer.onmessage = null;
  computer.terminate();
  armed = false;
  start += 1;
  awake = false;
  questions = { loom: null, script: null };
  for (const lane of LANES) {
    for (const step of STEPS) {
      const card = view[lane][step];
      // The script has nothing written down. Loom's cards say what the disk says, as soon as it is on again.
      if (lane === 'script' && !ended.script) card.state = 'off';
      else if (lane === 'loom' && card.state === 'doing') card.state = 'off';
    }
  }
  draw();
  $('#status').textContent = say.status.dead;
  poweredOn = turnOn();
  await Promise.all([poweredOn, new Promise((later) => setTimeout(later, 1200))]);
  for (const step of STEPS) if (view.script[step].state === 'off') view.script[step].state = 'pending';
  await play();
}

function draw() {
  for (const lane of LANES) {
    for (const step of STEPS) {
      const { state } = view[lane][step];
      const times = state === 'unknown' ? 0 : view[lane][step].times; // Loom can't know, so its card doesn't give it away.
      const card = $(`#${lane}-${step}`);
      card.dataset.state = state;
      card.toggleAttribute('data-harm', times > 1 && ['read', 'pay', 'tell'].includes(step));
      $('.state', card).textContent = say.state[state];
      $('.holes', card).replaceChildren(...Array.from({ length: times }, () => make('i')));
      $('.times', card).textContent = say.times(times);
    }
    for (const what of ['model', 'payment', 'email']) {
      const cell = $(`#${lane}-${what}`);
      const times = world[lane][what];
      cell.textContent = times === 0 ? say.none : what === 'payment' ? Array(times).fill('48,200').join(' + ') : `${times}`;
      cell.toggleAttribute('data-harm', times > 1);
    }
  }
  const running = awake && !(ended.loom && ended.script);
  $('#cut').hidden = $('#worst').hidden = !(start || awake) || (ended.loom && ended.script);
  $('#cut').disabled = !running;
  $('#worst').disabled = !running || Boolean(armed);
  $('#begin').hidden = !$('#cut').hidden;
  drawQuestion();
  if (ended.loom && ended.script) finish();
}

function drawQuestion() {
  const { loom, script } = questions;
  const doubt = Boolean(loom?.doubt);
  const asked = loom ?? script;
  const form = $('#ask');
  const which = loom && script && !doubt ? 'both' : loom ? 'loom' : 'script';
  const mark = asked ? `${which}${asked.step}${doubt}` : '';
  if (form.dataset.mark === mark) return;
  form.dataset.mark = mark;
  form.hidden = !asked;
  if (!asked) return;
  $('#status').textContent = say.status.waiting;
  $('.who', form).textContent = say.ask.who[which];
  $('.question', form).textContent = doubt ? say.ask.doubt[loom.step] : say.ask.approve({ ...asked.shown, pay: money(asked.shown.pay) });
  $('.why', form).textContent = doubt ? say.ask.doubtWhy : which === 'script' && answered ? say.ask.again : '';
  $('[value=yes]', form).textContent = doubt ? say.ask.doubtYes : say.ask.approveYes;
  $('[value=no]', form).textContent = doubt ? say.ask.doubtNo : say.ask.approveNo;
}

function finish() {
  $('#status').textContent = '';
  const { loom, script } = world;
  const first = ended.loom === 'rejected' ? say.verdict.rejected : loom.payment === 1 ? say.verdict.good : say.verdict.bad(loom.payment);
  $('#verdict').textContent = `${first} ${say.verdict.script(script.payment, money(48200 * script.payment))}`;
  $('#begin').textContent = say.again;
  document.documentElement.dataset.ended = '';
}

function build() {
  document.documentElement.lang = lang;
  document.title = say.title;
  for (const node of document.querySelectorAll('[data-say]')) node.textContent = say[node.dataset.say];
  Object.assign($('#other'), { textContent: say.other, href: `?lang=${say.otherLang}`, hreflang: say.otherLang });
  $('#begin').textContent = say.begin;
  $('#cut').textContent = say.cut;
  $('#worst').textContent = say.worst;
  for (const lane of LANES) {
    const row = make('section', undefined, { class: `lane ${lane}`, 'aria-label': say.lanes[lane] });
    const cards = make('ol');
    for (const step of STEPS) {
      const card = make('li', undefined, { id: `${lane}-${step}` });
      card.append(make('span', say.steps[step], { class: 'step' }), make('span', '', { class: 'holes', 'aria-hidden': 'true' }), make('span', '', { class: 'times' }), make('span', '', { class: 'state' }));
      cards.append(card);
    }
    row.append(make('h2', say.lanes[lane]), cards);
    $('#lanes').append(row);
  }
  $('#outside').append(make('dt', ''), ...LANES.map((lane) => make('dd', say.lanes[lane], { class: 'head' })));
  for (const what of ['model', 'payment', 'email']) $('#outside').append(make('dt', say[what]), ...LANES.map((lane) => make('dd', '', { id: `${lane}-${what}` })));
  for (const text of say.limit) $('#limits').append(make('li', text));
  fetch('./deaths.json').then((answer) => answer.json()).then(({ pairs }) => {
    const head = make('tr');
    head.append(...say.columns.map((text) => make('th', text, { scope: 'col' })));
    $('#measured').append(head, ...Object.entries(say.rows).map(([way, name]) => {
      const row = make('tr', undefined, { class: way });
      const { deaths, 'payment twice': twice, 'a person had to look': looked } = pairs[way];
      row.append(make('th', name, { scope: 'row' }), ...[deaths, twice, looked].map((n) => make('td', money(n))));
      return row;
    }));
  });
}

$('#begin').onclick = async () => {
  if (ended.loom) {
    computer.terminate();
    clean();
    $('#verdict').textContent = '';
    $('#begin').textContent = say.begin;
    delete document.documentElement.dataset.ended;
    poweredOn = turnOn();
  }
  $('#begin').disabled = true;
  $('#status').textContent = say.loading;
  draw();
  await play();
  $('#begin').disabled = false;
};
$('#cut').onclick = cut;
$('#worst').onclick = () => {
  armed = { loom: ended.loom ? -1 : world.loom.payment, script: ended.script ? -1 : world.script.payment };
  $('#status').textContent = say.status.armed;
  draw();
};
$('#ask').onsubmit = (event) => {
  event.preventDefault();
  const yes = event.submitter.value === 'yes';
  const { loom, script } = questions;
  $('#status').textContent = say.status.running;
  if (loom) computer.postMessage({ answer: ['loom', loom.run, loom.step, yes, loom.doubt ? '' : loom.seen] });
  if (script && !loom?.doubt) {
    computer.postMessage({ answer: ['script', '', '', yes, ''] });
    questions.script = null;
  }
  if (!loom?.doubt) answered += 1;
  questions.loom = null;
  draw();
};

build();
clean();
draw();
$('#status').textContent = say.loading;
poweredOn = turnOn();
poweredOn.then(() => {
  $('#begin').disabled = false;
  $('#status').textContent = say.status.idle;
  document.documentElement.dataset.ready = '';
});
