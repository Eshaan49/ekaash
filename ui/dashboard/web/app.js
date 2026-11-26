// Ekaash dashboard — draws a snapshot of Ekaash's state, fetched from Python about twice a second.
//
// SECURITY: transcripts and sources contain untrusted text (web pages, speech).
// Text is only ever inserted with textContent / createElement. Never use innerHTML,
// outerHTML, insertAdjacentHTML or eval here: the page can call into Python.
'use strict';

const POLL_MS = 500;
const GAUGE_CIRC = 2 * Math.PI * 34;   // gauge ring radius 34 (see index.html)
const DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
const STATE_LABELS = { idle: 'STANDING BY', listening: 'LISTENING', thinking: 'THINKING', speaking: 'SPEAKING' };

const $ = (id) => document.getElementById(id);

function setText(id, value) {
  const node = $(id);
  if (node) node.textContent = value === null || value === undefined ? '' : String(value);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function setChildren(id, nodes) {
  const parent = $(id);
  if (parent) parent.replaceChildren(...nodes);
}

const pad2 = (n) => String(n).padStart(2, '0');

// ---------------------------------------------------------------- clock
function tickClock() {
  const d = new Date();
  setText('date', `${DAYS[d.getDay()]} · ${pad2(d.getDate())} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`);
  setText('clock-hm', `${pad2(d.getHours())}:${pad2(d.getMinutes())}`);
  setText('clock-s', `:${pad2(d.getSeconds())}`);
}

// ---------------------------------------------------------------- panels
function renderOnline(online) {
  $('online').dataset.online = online ? 'true' : 'false';
  setText('online-text', online ? 'ONLINE' : 'OFFLINE');
  // The text box and mic only work while Ekaash is running.
  const title = online ? '' : "Ekaash isn't running";
  for (const id of ['cmd', 'mic']) {
    const node = $(id);
    node.disabled = !online || sending;
    node.title = title;
  }
}

// ---------------------------------------------------------------- sending commands
let sending = false;
let statusTimer = null;

function showStatus(text, kind) {
  const node = $('cmd-status');
  node.textContent = text;
  node.dataset.kind = kind || '';
  if (statusTimer) clearTimeout(statusTimer);
  statusTimer = setTimeout(() => { node.textContent = ''; node.dataset.kind = ''; }, 4000);
}

async function callApi(method, ...args) {
  const api = window.pywebview && window.pywebview.api;
  if (!api || typeof api[method] !== 'function') return { ok: false, error: 'Not connected to Ekaash.' };
  try {
    const result = await api[method](...args);
    return result && typeof result === 'object' ? result : { ok: false, error: 'No answer from Ekaash.' };
  } catch (err) {
    return { ok: false, error: 'Couldn’t reach Ekaash.' };
  }
}

async function sendTyped(event) {
  event.preventDefault();
  const input = $('cmd');
  const text = input.value.trim();
  if (!text || sending) return;
  sending = true;
  input.disabled = true;
  const result = await callApi('send_text', text);
  sending = false;
  input.disabled = $('online').dataset.online !== 'true';
  if (result.ok) {
    input.value = '';
    showStatus('SENT', 'ok');
  } else {
    showStatus(String(result.error || 'Not sent.'), 'error');
  }
  input.focus();
}

async function pushToTalk() {
  if (sending) return;
  const result = await callApi('push_to_talk');
  if (result.ok) showStatus('LISTENING… SPEAK NOW', 'ok');
  else showStatus(String(result.error || 'Not sent.'), 'error');
}

function renderState(state) {
  const s = STATE_LABELS[state] ? state : 'idle';
  document.body.dataset.state = s;
  setText('state-label', STATE_LABELS[s]);
  scheduleAnimations();
}

function setGauge(name, value, level, label) {
  const box = $(`g-${name}`);
  const arc = $(`g-${name}-arc`);
  const svg = box.querySelector('svg');
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    arc.setAttribute('stroke-dasharray', `0 ${GAUGE_CIRC.toFixed(1)}`);
    setText(`g-${name}-val`, '--');
    box.dataset.level = 'none';
    svg.setAttribute('aria-label', `${label} unknown`);
    return;
  }
  const v = Math.max(0, Math.min(100, Math.round(Number(value))));
  arc.setAttribute('stroke-dasharray', `${(GAUGE_CIRC * v / 100).toFixed(1)} ${GAUGE_CIRC.toFixed(1)}`);
  setText(`g-${name}-val`, v);
  box.dataset.level = level;
  svg.setAttribute('aria-label', `${label} ${v} percent`);
}

function renderSystem(sys) {
  const s = sys || {};
  setGauge('cpu', s.cpu, s.cpu >= 80 ? 'warn' : 'ok', 'CPU');
  setGauge('ram', s.ram, s.ram >= 85 ? 'warn' : 'ok', 'RAM');
  setGauge('disk', s.disk, s.disk >= 90 ? 'warn' : 'ok', 'Disk');
  const lowBattery = s.battery !== null && s.battery !== undefined && s.battery < 20 && !s.charging;
  setGauge('battery', s.battery, lowBattery ? 'warn' : 'good', s.charging ? 'Battery, charging,' : 'Battery');
  setText('g-battery-label', s.charging ? 'BATTERY ⚡' : 'BATTERY');
}

function renderTranscript(items) {
  const box = $('transcript');
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  if (!items || items.length === 0) {
    setChildren('transcript', [el('div', 'empty center-empty', 'Say “Hey Ekaash”, or type v in the terminal to talk.')]);
    return;
  }
  setChildren('transcript', items.map((m) => {
    const isUser = m.role === 'user';
    const node = el('div', `msg ${isUser ? 'user' : 'assistant'}`);
    node.append(el('span', 'who', isUser ? 'YOU' : 'EKAASH'), el('span', 'txt', m.text));
    return node;
  }));
  if (nearBottom) box.scrollTop = box.scrollHeight;
}

function renderSources(items) {
  if (!items || items.length === 0) {
    setChildren('sources', [el('div', 'empty', 'No sources yet')]);
    return;
  }
  setChildren('sources', items.map((s) => {
    const node = el('div', 'src');
    node.append(el('div', 'src-title', s.title), el('div', 'src-domain', s.domain));
    return node;
  }));
}

function renderTask(task) {
  if (!task) {
    setText('task-title', 'No active task');
    $('task-bar').style.width = '0%';
    setText('task-step', 'STANDING BY');
    return;
  }
  const total = Math.max(1, Number(task.total) || 1);
  const step = Math.max(0, Math.min(total, Number(task.step) || 0));
  setText('task-title', task.title);
  $('task-bar').style.width = `${Math.round((step / total) * 100)}%`;   // CSSOM: allowed by the CSP
  setText('task-step', `STEP ${step} OF ${total}${task.label ? ' · ' + String(task.label).toUpperCase() : ''}`);
}

function renderActivity(items) {
  if (!items || items.length === 0) {
    setChildren('activity', [el('div', 'empty', 'No activity yet')]);
    return;
  }
  setChildren('activity', items.map((a) => {
    const node = el('div', 'act');
    node.dataset.level = a.level === 'warn' ? 'warn' : 'info';
    node.append(el('span', 'act-time', a.time), el('span', 'act-text', a.text));
    return node;
  }));
}

function setStrip(id, text, ok) {
  setText(id, text === null || text === undefined || text === '' ? '--' : text);
  const node = $(id);
  if (ok === true || ok === false) node.dataset.ok = String(ok);
  else delete node.dataset.ok;
}

function renderStrip(strip) {
  const s = strip || {};
  setStrip('strip-wake', s.wake_word === true ? 'ARMED' : s.wake_word === false ? 'OFF' : null,
           s.wake_word === true ? true : null);
  setStrip('strip-mic', s.mic === true ? 'OK' : s.mic === false ? 'NOT FOUND' : null,
           s.mic === true || s.mic === false ? s.mic : null);
  setStrip('strip-stt', s.stt ? String(s.stt).toUpperCase() : null, null);
  setStrip('strip-llm', s.llm ? String(s.llm).toUpperCase() : null, null);
  setStrip('strip-last', typeof s.last_reply_s === 'number' ? `${s.last_reply_s.toFixed(1)}s` : null, null);
  setStrip('strip-mem', typeof s.memory_msgs === 'number' ? `${s.memory_msgs} MSGS` : null, null);
}

// Redraw only the parts that changed, so scrolling and animations aren't disturbed.
const lastJson = {};
function changed(key, value) {
  const json = JSON.stringify(value === undefined ? null : value);
  if (lastJson[key] === json) return false;
  lastJson[key] = json;
  return true;
}

function render(snap) {
  const s = snap || {};
  if (changed('online', s.online)) renderOnline(!!s.online);
  if (changed('state', s.state)) renderState(s.state);
  if (changed('system', s.system)) renderSystem(s.system);
  if (changed('transcript', s.transcript)) renderTranscript(s.transcript);
  if (changed('sources', s.sources)) renderSources(s.sources);
  if (changed('task', s.task)) renderTask(s.task);
  if (changed('activity', s.activity)) renderActivity(s.activity);
  if (changed('strip', s.strip)) renderStrip(s.strip);
}

// ---------------------------------------------------------------- animation frame rate
// WebView2 draws ~60 frames/s while anything moves, which measured ~35-45% of one CPU core
// on this laptop no matter which effect was moving. The animations stay defined in CSS
// (durations per state included); here they are paused and stepped at ANIM_FPS instead,
// cutting the frames drawn by ~60%. CSS transitions (gauge arcs) are left alone.
const ANIM_FPS = 24;
const ANIM_FPS_IDLE = 12;      // idle motion is slow (40 s ring turns), so fewer frames suffice
let animTimer = null;
let animFps = 0;
function scheduleAnimations() {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const fps = document.body.dataset.state === 'idle' ? ANIM_FPS_IDLE : ANIM_FPS;
  if (fps === animFps) return;
  animFps = fps;
  if (animTimer) clearInterval(animTimer);
  animTimer = setInterval(stepAnimations, Math.round(1000 / fps));
}
function stepAnimations() {
  if (document.hidden) return;
  const now = performance.now();
  for (const anim of document.getAnimations()) {
    if (!(anim instanceof CSSAnimation)) continue;
    if (anim.playState !== 'paused') anim.pause();
    anim.currentTime = now;
  }
}

// ---------------------------------------------------------------- polling
async function poll() {
  try {
    render(await window.pywebview.api.get_snapshot());
  } catch (err) {
    renderOnline(false);
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

tickClock();
setInterval(tickClock, 1000);
$('cmd-form').addEventListener('submit', sendTyped);
$('mic').addEventListener('click', pushToTalk);
render({ online: false, state: 'idle' });
let polling = false;
function startPolling() {
  if (polling) return;
  polling = true;
  window.__ekaashBridge = true;
  poll();
}
if (window.pywebview && window.pywebview.api && window.pywebview.api.get_snapshot) startPolling();
else window.addEventListener('pywebviewready', startPolling);
