/* Chinese/Japanese Sports English Subtitler — GUI logic (vanilla JS, no build step) */
'use strict';

const state = {
  settings: {},
  presets: { asr: [], llm: {}, steps: [] },
  modes: [],
  status: null,
  cursor: 0,
  polling: null,
  running: false,
  results: null,
  glossaryFile: '',
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/* ------------------------------------------------------------------ utils */
function toast(msg, isErr = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.toggle('err', isErr);
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 4200);
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
  if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
  return data;
}

const post = (path, body) => api(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body || {}),
});

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function fmtSec(ms) { return (ms / 1000).toFixed(1) + 's'; }

function shortPath(p, keep = 46) {
  if (!p) return '';
  if (p.length <= keep) return p;
  return '…' + p.slice(-keep);
}

/* --------------------------------------------------------------- status */
async function loadStatus() {
  try {
    state.status = await api('/api/status');
  } catch (err) {
    toast('Could not read status: ' + err.message, true);
    return;
  }
  const { tools, secrets, ollama } = state.status;
  const pill = (key, ok, label, title) => {
    const el = document.querySelector(`[data-pill="${key}"]`);
    if (!el) return;
    el.classList.remove('ok', 'bad', 'warn');
    el.classList.add(ok === 'warn' ? 'warn' : ok ? 'ok' : 'bad');
    el.textContent = label;
    el.title = title || '';
  };
  pill('ffmpeg', tools.ffmpeg, tools.ffmpeg ? 'ffmpeg ✓' : 'ffmpeg missing',
    tools.ffmpeg_path || 'Install: winget install Gyan.FFmpeg');
  const asrOk = tools.crispasr || tools.faster_whisper;
  pill('asr', asrOk, tools.crispasr ? 'CrispASR ✓' : tools.faster_whisper ? 'faster-whisper' : 'ASR missing',
    tools.crispasr_path || 'Install CrispASR or faster-whisper');
  const provider = state.settings.llm_provider || 'deepseek';
  const keySet = (secrets[provider] || {}).set;
  pill('llm', provider === 'ollama' ? true : keySet,
    provider === 'ollama' ? 'local LLM' : keySet ? `${provider} key ✓` : `${provider} key missing`,
    keySet ? 'Key loaded from .env' : 'Add the key to .env');
  pill('ollama', ollama.ok ? true : 'warn', ollama.ok ? 'Ollama ✓' : 'Ollama off', ollama.message);
}

/* --------------------------------------------------------------- settings */
function readForm() {
  const s = { ...state.settings };
  $$('[data-field]').forEach((el) => {
    const key = el.dataset.field;
    if (key === 'asr_preset' || key === 'workflow') return;
    if (el.type === 'checkbox') s[key] = el.checked;
    else if (key === 'max_lines' || el.type === 'number' || el.type === 'range') {
      const n = Number(el.value);
      s[key] = Number.isFinite(n) ? n : state.settings[key];
    } else if (key === 'glossary_files') s[key] = el.value.split(';').map(v=>v.trim()).filter(Boolean); else s[key] = el.value;
  });
  s.steps = $$('.step-chip.on').map((c) => c.dataset.step);
  if (s.steps.length === state.presets.steps.length) s.steps = [];
  return s;
}

function applySettings(settings) {
  state.settings = settings;
  $$('[data-field]').forEach((el) => {
    const key = el.dataset.field;
    if (key === 'asr_preset') return;
    const value = key === 'glossary_files' ? (settings[key] || []).join('; ') : settings[key];
    if (el.type === 'checkbox') el.checked = !!value;
    else if (value !== undefined && value !== null) el.value = value;
  });
  // slider read-outs
  const val = (id) => {
    const out = document.querySelector(`#v-${id}`);
    const input = document.querySelector(`[data-field="${id}"]`);
    if (!out || !input) return;
    const v = Number(input.value);
    out.textContent = id.endsWith('_ms') ? `${(v / 1000).toFixed(2)}s` : v;
  };
  ['max_chars_line', 'max_cps', 'min_duration_ms', 'max_duration_ms', 'min_gap_ms'].forEach(val);
  // steps chips
  const chosen = new Set(settings.steps && settings.steps.length ? settings.steps : state.presets.steps.map((s) => s.id));
  $$('.step-chip').forEach((c) => c.classList.toggle('on', chosen.has(c.dataset.step)));
  // mode cards
  renderModes();
  renderAsrPreset();
  renderLlmProvider();
  renderMediaMeta(settings._resolved ? { path: settings.source } : null);
}

/* -------------------------------------------------------------- workflows */
function renderWorkflows() {
  const sel = $('#workflow-select');
  if (!sel || !state.workflows) return;
  sel.innerHTML = '';
  state.workflows.forEach((wf) => {
    const opt = document.createElement('option');
    opt.value = wf.id;
    opt.textContent = wf.label;
    sel.appendChild(opt);
  });
  sel.value = state.settings.workflow || (state.workflows[0] && state.workflows[0].id) || '';
  renderWorkflowNote();
}

function renderWorkflowNote() {
  const wf = (state.workflows || []).find((x) => x.id === state.settings.workflow)
    || (state.workflows || [])[0];
  const host = $('#workflow-note');
  if (!wf || !host) return;
  host.innerHTML = `<p class="why">${wf.summary}</p><p><b>Why:</b> ${wf.why}</p>` +
    `<p class="why"><b>Trade-offs:</b></p><ul>${(wf.drawbacks || []).map((d) => `<li>${d}</li>`).join('')}</ul>` +
    `<p class="why"><b>Needs:</b> ${(wf.requires || []).join(' · ') || 'nothing extra'}</p>`;
}

/* ----------------------------------------------------------------- modes */
function renderModes() {
  const host = $('#modes');
  host.innerHTML = '';
  state.modes.forEach((mode) => {
    const btn = document.createElement('button');
    btn.className = 'mode' + (mode.id === state.settings.mode ? ' active' : '');
    btn.innerHTML = `<span class="mode-label">${esc(mode.label)}</span><span class="mode-blurb">${esc(mode.blurb)}</span>`;
    btn.onclick = () => selectMode(mode);
    host.appendChild(btn);
  });
  const current = state.modes.find((m) => m.id === state.settings.mode);
  $('#mode-hint').textContent = current ? current.context : '';
  renderGlossaryFiles();
}

function selectMode(mode) {
  state.settings = readForm(); state.settings.mode = mode.id;
  const timing = mode.timing || {};
  Object.keys(timing).forEach((key) => {
    if (key in state.settings) state.settings[key] = timing[key];
  });
  applySettings(state.settings);
  loadGlossary();
}

/* --------------------------------------------------------------- engines */
function modeLanguage() {
  const mode = (state.modes || []).find((m) => m.id === state.settings.mode);
  return (mode && mode.language) || 'ja';
}

function warnModelLanguage() { /* language only changes the hotword list, not the model */
}

function renderAsrPreset() {
  const sel = $('#asr-preset');
  sel.innerHTML = '';
  state.presets.asr.forEach((p) => {
    const opt = document.createElement('option');
    opt.value = p.id;
    opt.textContent = p.label;
    sel.appendChild(opt);
  });
  const current = state.presets.asr.find(
    (p) => p.engine === state.settings.asr_engine && (p.backend === state.settings.asr_backend || !p.backend)
  ) || state.presets.asr[0];
  if (current) {
    sel.value = current.id;
    const lang = modeLanguage();
    const model = (current.model || '').toLowerCase();
    const japaneseOnly = model.includes('kotoba') || current.backend === 'haas' || current.backend === 'reazonspeech';
    $('#asr-note').textContent = `${current.quality} · ${current.speed} — ${current.notes}` +
      (lang === 'zh' && japaneseOnly ? ' ⚠ This model is Japanese-only; choose a Chinese-capable model below.' : '');
    state.settings.asr_engine = current.engine;
    state.settings.asr_backend = current.backend;
    if (current.model) state.settings.asr_model = current.model;
    $('#asr-note').textContent = `${current.quality} · ${current.speed} — ${current.notes}`;
  }
}

function renderLlmProvider() {
  const sel = $('#llm-provider');
  sel.innerHTML = '';
  Object.entries(state.presets.llm).forEach(([id, p]) => {
    const opt = document.createElement('option');
    opt.value = id;
    opt.textContent = p.label;
    sel.appendChild(opt);
  });
  sel.value = state.settings.llm_provider || 'deepseek';
  const preset = state.presets.llm[sel.value] || {};
  $('#llm-url-hint').textContent = preset.model_hint ? `— ${preset.model_hint}` : '';
  const help = $('#llm-help');
  if (help) {
    const needsKey = ['ollama', 'lmstudio'].includes(sel.value) ? 'No key needed (local server).'
      : `Set ${sel.value === 'custom' ? 'CUSTOM_API_KEY' : (sel.value.toUpperCase() + '_API_KEY')} in .env.`;
    help.textContent = (preset.model_hint || '') + ' ' + needsKey +
      (sel.value === 'custom' ? ' Enter your server base URL below.' : '');
  }
}

/* --------------------------------------------------------------- media */
function renderMediaMeta(info) {
  const host = $('#media-meta');
  host.innerHTML = '';
  const path = (state.settings && state.settings.source) || '';
  if (!path) { host.innerHTML = '<span class="chip">no file selected</span>'; return; }
  if (!info || !info.duration_ms) { host.innerHTML = `<span class="chip">${esc(shortPath(path, 60))}</span>`; return; }
  const chips = [
    `${(info.duration_ms / 60000).toFixed(1)} min`,
    info.has_video ? `${info.width}×${info.height} @ ${info.fps}fps` : 'audio only',
    info.has_audio ? 'audio ✓' : 'NO AUDIO',
  ];
  chips.forEach((c) => {
    const el = document.createElement('span');
    el.className = 'chip';
    el.textContent = c;
    host.appendChild(el);
  });
}

async function probeSource() {
  const path = $('#source-path').value.trim();
  if (!path) return;
  try {
    const info = await post('/api/probe', { path });
    renderMediaMeta(info);
    if (info.exists === false) toast('That file does not exist.', true);
  } catch (err) { /* quiet */ }
}

/* ------------------------------------------------------------- glossary */
function glossaryFiles() {
  const files = new Set();
  state.modes.forEach((m) => (m.glossary || []).forEach((f) => files.add(f)));
  return Array.from(files);
}

function renderGlossaryFiles() {
  const sel = $('#glossary-file');
  const current = sel.value;
  sel.innerHTML = '<option value="">Merged dictionary for this mode</option>';
  glossaryFiles().forEach((file) => {
    const opt = document.createElement('option');
    opt.value = file;
    opt.textContent = file.replace('dictionaries/', '');
    sel.appendChild(opt);
  });
  if (current) sel.value = current;
}

async function loadGlossary() {
  const file = $('#glossary-file').value;
  state.glossaryFile = file;
  try {
    const data = await api('/api/glossary' + (file ? `?path=${encodeURIComponent(file)}` : ''));
    const body = $('#gloss-body');
    body.innerHTML = '';
    const terms = data.terms || [];
    terms.slice(0, 400).forEach((t) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td>${esc(t.source)}</td><td>${esc(t.target)}</td><td>${esc(t.notes || '')}</td>`;
      body.appendChild(tr);
    });
    $('#gloss-count').textContent = `${terms.length} terms loaded${terms.length > 400 ? ' (showing first 400)' : ''} — ${data.path}`;
    renderGlossIssues(data.issues || []);
  } catch (err) {
    toast('Glossary: ' + err.message, true);
  }
}

function renderGlossIssues(issues) {
  const host = $('#gloss-issues');
  host.innerHTML = '';
  issues.slice(0, 12).forEach((i) => {
    const el = document.createElement('div');
    el.className = 'issue ' + (i.level === 'error' ? 'error' : '');
    el.textContent = `${i.source}: ${i.message}`;
    host.appendChild(el);
  });
}

async function addGlossTerm() {
  const source = $('#gloss-source').value.trim();
  const target = $('#gloss-target').value.trim();
  if (!source || !target) { toast('Both Japanese and English are required.', true); return; }
  const file = $('#glossary-file').value || defaultGlossaryForMode();
  try {
    const res = await post('/api/glossary/add', { path: file, source, target });
    toast(res.added ? `Added “${source}” → “${target}”` : 'That term already exists.');
    $('#gloss-source').value = '';
    $('#gloss-target').value = '';
    loadGlossary();
  } catch (err) { toast('Add failed: ' + err.message, true); }
}

function defaultGlossaryForMode() {
  const mode = state.modes.find((m) => m.id === state.settings.mode);
  const files = (mode && mode.glossary) || [];
  return files[files.length - 1] || 'dictionaries/baseball_glossary.csv';
}

/* ------------------------------------------------------------------ steps */
function renderSteps() {
  const host = $('#steps-pick');
  host.innerHTML = '';
  state.presets.steps.forEach((step) => {
    const el = document.createElement('div');
    el.className = 'step-chip';
    el.dataset.step = step.id;
    el.textContent = step.label;
    el.title = step.hint;
    el.onclick = () => el.classList.toggle('on');
    host.appendChild(el);
  });
  resetSteps();
}

function resetSteps() {
  $$('.step-chip').forEach((c) => c.classList.add('on'));
  state.settings.steps = [];
}

/* -------------------------------------------------------------------- run */
function renderPipeline(stepState, statusMap) {
  const host = $('#steps-list');
  if (!host.children.length) {
    host.innerHTML = '';
    state.presets.steps.forEach((s) => {
      const li = document.createElement('li');
      li.dataset.step = s.id;
      li.innerHTML = `<span class="dot"></span><div><div>${esc(s.label)}</div><div class="hint">${esc(s.hint)}</div></div><span class="state">pending</span>`;
      host.appendChild(li);
    });
  }
  Array.from(host.children).forEach((li) => {
    const id = li.dataset.step;
    const status = statusMap && statusMap[id];
    li.classList.remove('active', 'done', 'failed', 'skipped');
    const stateEl = li.querySelector('.state');
    if (status === 'done') { li.classList.add('done'); stateEl.textContent = 'done'; }
    else if (status === 'skipped') { li.classList.add('skipped'); stateEl.textContent = 'skipped'; }
    else if (status === 'failed') { li.classList.add('failed'); stateEl.textContent = 'failed'; }
    else if (stepState && stepState === id) { li.classList.add('active'); stateEl.textContent = 'running'; }
    else stateEl.textContent = 'pending';
  });
}

function appendLogs(logs) {
  if (!logs.length) return;
  const log = $('#log');
  logs.forEach((rec) => {
    const line = document.createElement('div');
    line.className = 'l-' + rec.level;
    const t = new Date(rec.ts * 1000).toLocaleTimeString();
    line.textContent = `${t} ${rec.text}`;
    log.appendChild(line);
  });
  while (log.children.length > 2000) log.removeChild(log.firstChild);
  log.scrollTop = log.scrollHeight;
}

async function poll() {
  try {
    const data = await api(`/api/job?since=${state.cursor}`);
    state.cursor = data.cursor || state.cursor;
    appendLogs(data.logs || []);
    const s = data.state;
    if (!s) return;
    state.results = s;
    const pct = s.step_total ? Math.round(((s.step_index - 1) + (s.step_percent || 0) / 100) / s.step_total * 100) : 0;
    $('#progress-bar').style.width = `${Math.min(100, Math.max(0, pct))}%`;
    const statusEl = $('#run-status');
    statusEl.classList.remove('err', 'ok');
    if (s.failed) { statusEl.textContent = 'Failed: ' + s.error; statusEl.classList.add('err'); }
    else if (s.cancelled) { statusEl.textContent = 'Cancelled.'; }
    else if (s.finished) { statusEl.textContent = `Finished in ${s.elapsed}s — ${Object.keys(s.outputs || {}).length} files written.`; statusEl.classList.add('ok'); }
    else if (s.running) { statusEl.textContent = `${s.step || 'starting'} · ${s.step_percent || 0}% · ${s.elapsed}s`; }
    else statusEl.textContent = 'Ready.';
    const statusMap = {};
    (s.steps || []).forEach((st) => { statusMap[st.id] = st.status; });
    renderPipeline(s.step, s.running ? statusMap : statusMap);
    if (s.running) {
      $('#btn-run').disabled = true;
      $('#btn-cancel').disabled = false;
    } else {
      $('#btn-run').disabled = false;
      $('#btn-cancel').disabled = true;
      if (state.polling) { clearInterval(state.polling); state.polling = null; }
      if (s.finished || s.failed) renderResults(s);
    }
  } catch (err) {
    console.error(err);
  }
}

async function runPreflight(settings) {
  const host = $('#preflight');
  if (host) host.innerHTML = '<div class="note">Checking…</div>';
  try {
    const res = await post('/api/preflight', settings);
    if (host) {
      host.innerHTML = res.checks.map((c) => `<div class="pf-row ${c.ok ? '' : 'bad'}">` +
        `<span class="mark">${c.ok ? 'ok' : 'x'}</span><b>${c.label}</b>` +
        (c.ok ? '' : `<span class="fix">${c.detail}</span>`) + '</div>').join('');
    }
    return res.ok;
  } catch (err) {
    if (host) host.innerHTML = `<div class="pf-row bad"><span class="mark">x</span>${err.message}</div>`;
    return false;
  }
}

async function startRun() {
  const settings = readForm();
  if (!settings.source) { toast('Choose a video or audio file first.', true); return; }
  state.settings = settings; settings.steps = settings.steps || [];
  try {
    $('#log').innerHTML = '';
    state.cursor = 0;
    await post('/api/settings', settings);
    await post('/api/run', { settings });
    $('#btn-run').disabled = true;
    $('#btn-cancel').disabled = false;
    $('#progress-bar').style.width = '0%';
    $('#run-status').textContent = 'Starting…';
    $('#results-card').classList.remove('show');
    if (!state.polling) state.polling = setInterval(poll, 700);
  } catch (err) {
    toast('Could not start: ' + err.message, true);
    $('#btn-run').disabled = false;
  }
}

async function cancelRun() {
  try {
    await post('/api/cancel', {});
    $('#run-status').textContent = 'Cancelling…';
  } catch (err) { toast(err.message, true); }
}

/* ---------------------------------------------------------------- results */
function renderResults(s) {
  const stats = s.stats || {};
  const qc = stats.qc || {};
  const qcHost = $('#qc');
  qcHost.innerHTML = '';
  const stat = (k, v, cls) => {
    const el = document.createElement('div');
    el.className = 'stat ' + (cls || '');
    el.innerHTML = `<div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>`;
    qcHost.appendChild(el);
  };
  if (qc.cues !== undefined) {
    stat('cues', qc.cues, '');
    stat('score', `${qc.score}/100`, qc.score >= 85 ? 'good' : qc.score >= 60 ? 'warn' : 'bad');
    stat('errors', qc.errors, qc.errors ? 'bad' : 'good');
    stat('warnings', qc.warnings, qc.warnings ? 'warn' : 'good');
    stat('avg CPS', qc.cps_avg, qc.cps_avg > 20 ? 'warn' : 'good');
    stat('max CPS', qc.cps_max, qc.cps_max > 24 ? 'warn' : 'good');
  }
  const out = $('#outputs');
  out.innerHTML = '';
  const outputs = s.outputs || {};
  Object.entries(outputs).forEach(([kind, path]) => {
    const row = document.createElement('div');
    row.className = 'outfile';
    const name = path.split(/[\\/]/).pop();
    row.innerHTML = `
      <div><div class="fname" title="${esc(path)}">${esc(name)}</div><div class="kind">${esc(kind.replace(/_/g, ' '))}</div></div>
      <div class="acts">
        <button class="btn ghost small" data-act="open" data-path="${esc(path)}">Folder</button>
        <button class="btn ghost small" data-act="dl" data-path="${esc(path)}">Download</button>
      </div>`;
    out.appendChild(row);
  });
  out.querySelectorAll('button').forEach((btn) => {
    btn.onclick = async () => {
      const path = btn.dataset.path;
      if (btn.dataset.act === 'open') {
        try { await post('/api/open', { path }); } catch (err) { toast(err.message, true); }
      } else {
        window.open('/api/file?path=' + encodeURIComponent(path), '_blank');
      }
    };
  });

  // Preview player
  const vtt = outputs.english_vtt || outputs.bilingual_srt || outputs.english_srt;
  const media = state.settings.source;
  const isVideo = media && !/\.(wav|mp3|m4a|flac|ogg|opus)$/i.test(media);
  const preview = $('#preview');
  if (vtt && isVideo) {
    preview.classList.add('show');
    const video = $('#preview-video');
    video.src = '/api/media?path=' + encodeURIComponent(media);
    const track = $('#preview-subs');
    track.src = '/api/subs?path=' + encodeURIComponent(vtt);
    video.load();
  } else if (vtt) {
    preview.classList.remove('show');
  }
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  try {
    const [presets, modes, settings, workflows] = await Promise.all([
      api('/api/presets'),
      api('/api/modes'),
      api('/api/settings'),
      api('/api/workflows'),
    ]);
    state.presets = presets;
    state.workflows = workflows.workflows || [];
    state.modes = modes;
    renderSteps();
    applySettings(settings);
    await loadStatus();
    loadGlossary();
    renderPipeline(null, {});
  } catch (err) {
    toast('Startup failed: ' + err.message, true);
    return;
  }

  // ---- wiring
  $('#btn-browse').onclick = async () => {
    try {
      const res = await post('/api/browse', { kind: 'file' });
      if (res.path) {
        $('#source-path').value = res.path;
        state.settings.source = res.path;
        probeSource();
      }
    } catch (err) { toast(err.message, true); }
  };
  $('#btn-open-src').onclick = async () => {
    const path = $('#source-path').value.trim();
    if (!path) return;
    try { await post('/api/open', { path }); } catch (err) { toast(err.message, true); }
  };
  $('#btn-browse-out').onclick = async () => {
    try {
      const res = await post('/api/browse', { kind: 'dir' });
      if (res.path) {
        const el = document.querySelector('[data-field="out_dir"]');
        el.value = res.path;
        state.settings.out_dir = res.path;
      }
    } catch (err) { toast(err.message, true); }
  };
  $('#source-path').addEventListener('change', () => {
    state.settings.source = $('#source-path').value.trim();
    probeSource();
    runPreflight(readForm());
  });
  $('#source-path').addEventListener('blur', probeSource);

  $('#asr-preset').onchange = (e) => {
    const p = state.presets.asr.find((x) => x.id === e.target.value);
    if (!p) return;
    state.settings.asr_engine = p.engine;
    state.settings.asr_backend = p.backend;
    state.settings.asr_model = p.model || 'auto';
    $('#asr-note').textContent = `${p.quality} · ${p.speed} — ${p.notes}`;
  };
  $('#workflow-select').onchange = async (e) => {
    const id = e.target.value;
    const wf = state.workflows.find((w) => w.id === id);
    if (!wf) return;
    try {
      const res = await post('/api/workflow', { id });
      state.settings = res.settings;
      applySettings(res.settings);
      loadStatus();
    } catch (err) {
      // Server unavailable or rejected: apply the preset locally so the form still reflects it.
      state.settings = { ...state.settings, ...(wf.settings || {}), workflow: id, steps: wf.steps || [] };
      applySettings(state.settings);
      toast('Applied locally — could not reach the server.', true);
    }
    toast('Workflow: ' + wf.label);
  };
  $('#llm-provider').onchange = (e) => {
    state.settings.llm_provider = e.target.value;
    state.settings.llm_model = '';
    state.settings.llm_base_url = '';
    const el = document.querySelector('[data-field="llm_model"]');
    if (el) el.value = '';
    renderLlmProvider();
    renderWorkflows();
    loadStatus();
  };
  $$('[data-field]').forEach((el) => {
    if (el.type === 'range') el.addEventListener('input', () => applySettings(readForm()));
  });
  $$('[data-field="mt_provider"], [data-field="vision_provider"]').forEach((el) => {
    el.addEventListener('change', () => { state.settings[el.dataset.field] = el.value; });
  });
  $('#btn-reset-timing').onclick = () => {
    const mode = state.modes.find((m) => m.id === state.settings.mode);
    if (mode) selectMode(mode);
  };
  $('#glossary-file').onchange = loadGlossary;
  $('#btn-gloss-add').onclick = addGlossTerm;
  $('#btn-glossary-lint').onclick = async () => {
    const file = $('#glossary-file').value || defaultGlossaryForMode();
    try {
      const res = await post('/api/glossary/lint', { path: file });
      renderGlossIssues(res.issues || []);
      toast(`${res.count} terms, ${(res.issues || []).length} issue(s).`);
    } catch (err) { toast(err.message, true); }
  };
  renderWorkflowNote();
  $('#btn-run').onclick = startRun;
  $('#btn-cancel').onclick = cancelRun;
  $('#btn-clear-log').onclick = () => { $('#log').innerHTML = ''; };

  // resume an in-flight job if the page was reloaded
  poll();
  state.polling = setInterval(poll, 1200);
  setTimeout(() => { if (!state.running) { /* idle poll keeps pills fresh */ } }, 10);
}

document.addEventListener('DOMContentLoaded', boot);
