// SOLVO shared helpers: escaping, requests with upload progress, toasts, notifications, voice recorder, file picker.
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const md = s => esc(s).replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/\n/g,'<br>');
  const H = {'X-Requested-With': 'solvo'};
  const parseDate = s => { if (!s) return null; const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : String(s).replace(' ', 'T') + 'Z'); return isNaN(d) ? null : d; };
  const when = s => { const d = parseDate(s); return d ? d.toLocaleString([], {day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'}) : ''; };

  async function req(url, opts = {}) {
    try {
      const r = await fetch(url, opts);
      return {ok: r.ok, status: r.status, data: await r.json().catch(() => ({}))};
    } catch (e) { return {ok: false, status: 0, data: {error: 'Could not reach the server. Check your connection and try again.'}}; }
  }
  const get = url => req(url);
  const post = (url, body) => req(url, {method: 'POST', headers: {'Content-Type': 'application/json', ...H}, body: JSON.stringify(body || {})});

  // multipart upload with progress (fetch cannot report upload progress, XHR can)
  function postForm(url, fd, onProgress) {
    return new Promise(resolve => {
      const x = new XMLHttpRequest();
      x.open('POST', url);
      x.setRequestHeader('X-Requested-With', 'solvo');
      x.upload.onprogress = e => { if (e.lengthComputable && onProgress) onProgress(Math.round(100 * e.loaded / e.total)); };
      x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) {} resolve({ok: x.status >= 200 && x.status < 300, status: x.status, data: d}); };
      x.onerror = () => resolve({ok: false, status: 0, data: {error: 'The upload failed. Check your connection and try again.'}});
      x.send(fd);
    });
  }

  function toast(msg, type = 'ok') {
    const box = document.getElementById('toasts'); if (!box) return;
    const t = document.createElement('div'); t.className = 'toast ' + type; t.textContent = msg; box.appendChild(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 400); }, 4500);
  }

  const fmtSize = n => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
  const fmtTime = s => String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');

  function mediaHtml(list) {
    if (!list || !list.length) return '';
    return '<div class="media-grid">' + list.map(a => {
      if (a.kind === 'image') return `<a href="${a.url}" target="_blank" rel="noopener"><img src="${a.url}" alt="${esc(a.name)}" loading="lazy"></a>`;
      if (a.kind === 'audio') return `<div class="media-audio"><small>🎙️ ${esc(a.name)}</small><audio controls preload="none" src="${a.url}"></audio></div>`;
      return `<div class="media-video"><small>🎬 ${esc(a.name)}</small><video controls preload="metadata" src="${a.url}"></video></div>`;
    }).join('') + '</div>';
  }

  // ------------------------------------------------------------------ notifications bell
  const bell = document.getElementById('bell');
  if (bell) {
    const panel = document.getElementById('notifPanel'), list = document.getElementById('notifList'), count = document.getElementById('bellCount');
    let maxId = null;
    async function load(first) {
      const {ok, data} = await get('/api/notifications'); if (!ok) return;
      count.hidden = !data.unread; count.textContent = data.unread > 99 ? '99+' : data.unread;
      list.innerHTML = data.items.length ? data.items.map(n => `<button type="button" class="notif ${n.is_read ? '' : 'unread'}" data-id="${n.id}" data-link="${esc(n.link)}"><b>${esc(n.title)}</b>${n.body ? `<span>${esc(n.body)}</span>` : ''}<small>${esc(when(n.created_at))}</small></button>`).join('')
        : '<p class="muted small pad">You have no notifications yet.</p>';
      const newest = data.items.length ? data.items[0].id : 0;
      if (maxId !== null && newest > maxId) {
        const fresh = data.items.filter(n => n.id > maxId);
        document.dispatchEvent(new CustomEvent('solvo:notifications', {detail: fresh}));
        fresh.slice(0, 2).forEach(n => toast(n.title, 'info'));
      }
      maxId = Math.max(maxId || 0, newest);
    }
    bell.addEventListener('click', e => { e.stopPropagation(); panel.hidden = !panel.hidden; bell.setAttribute('aria-expanded', String(!panel.hidden)); });
    document.addEventListener('click', e => { if (!panel.hidden && !panel.contains(e.target)) { panel.hidden = true; bell.setAttribute('aria-expanded', 'false'); } });
    list.addEventListener('click', async e => {
      const b = e.target.closest('.notif'); if (!b) return;
      await post('/api/notifications/read', {ids: [b.dataset.id]}); load();
      const l = b.dataset.link; if (l && l.startsWith('#')) { panel.hidden = true; document.dispatchEvent(new CustomEvent('solvo:goto', {detail: l.slice(1)})); const el = document.getElementById(l.slice(1)); if (el) el.scrollIntoView({behavior: 'smooth'}); }
    });
    document.getElementById('notifReadAll').addEventListener('click', async () => { await post('/api/notifications/read', {}); load(); });
    load(); setInterval(load, 20000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  }

  // ------------------------------------------------------------------ voice recorder (record / pause / resume / stop / replay / delete)
  function createRecorder(root, opts = {}) {
    const maxSec = opts.maxSeconds || 300;
    const supported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
    if (!supported) { root.innerHTML = '<p class="tiny">Voice recording is not supported in this browser. Please use a recent version of Chrome, Edge, Firefox or Safari.</p>'; return {getFile: () => null, isBusy: () => false, reset() {}}; }
    root.innerHTML = `<div class="rec"><div class="rec-bar"><button type="button" class="btn btn-small rec-start">● Record</button><button type="button" class="btn btn-small btn-light rec-pause" hidden>⏸ Pause</button><button type="button" class="btn btn-small btn-light rec-resume" hidden>▶ Resume</button><button type="button" class="btn btn-small btn-light rec-stop" hidden>⏹ Stop</button><span class="rec-time" aria-live="off">00:00</span><span class="rec-dot" hidden></span></div><div class="rec-play" hidden><audio controls></audio><button type="button" class="link-btn rec-del">🗑️ Delete recording</button></div><p class="tiny rec-msg"></p></div>`;
    const $ = s => root.querySelector(s);
    const startB = $('.rec-start'), pauseB = $('.rec-pause'), resumeB = $('.rec-resume'), stopB = $('.rec-stop'), timeEl = $('.rec-time'), dot = $('.rec-dot'), play = $('.rec-play'), audio = $('audio'), msg = $('.rec-msg');
    let mr = null, chunks = [], stream = null, tick = null, base = 0, seg = 0, file = null, url = null, state = 'idle';
    const elapsed = () => base + (state === 'recording' ? Math.floor((Date.now() - seg) / 1000) : 0);
    const show = () => { startB.hidden = state !== 'idle'; pauseB.hidden = state !== 'recording'; resumeB.hidden = state !== 'paused'; stopB.hidden = state === 'idle'; dot.hidden = state !== 'recording'; timeEl.textContent = fmtTime(Math.min(elapsed(), maxSec)); };
    const release = () => { clearInterval(tick); if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; };
    function pickType() { for (const t of ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']) if (MediaRecorder.isTypeSupported(t)) return t; return ''; }

    startB.addEventListener('click', async () => {
      msg.textContent = '';
      try { stream = await navigator.mediaDevices.getUserMedia({audio: true}); }
      catch (e) { msg.textContent = 'Microphone access was blocked. Allow the microphone in your browser settings and try again.'; return; }
      chunks = []; base = 0; seg = Date.now();
      try { const t = pickType(); mr = t ? new MediaRecorder(stream, {mimeType: t}) : new MediaRecorder(stream); }
      catch (e) { release(); msg.textContent = 'Recording could not be started in this browser.'; return; }
      mr.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
      mr.onstop = () => {
        release();
        const mime = ((mr.mimeType || 'audio/webm').split(';')[0]) || 'audio/webm';
        const blob = new Blob(chunks, {type: mime});
        if (!blob.size) { msg.textContent = 'Nothing was recorded. Please try again.'; state = 'idle'; show(); return; }
        const ext = mime.includes('mp4') ? 'm4a' : mime.includes('ogg') ? 'ogg' : 'webm';
        file = new File([blob], 'voice-message.' + ext, {type: mime});
        if (url) URL.revokeObjectURL(url); url = URL.createObjectURL(blob); audio.src = url; play.hidden = false;
        state = 'idle'; startB.hidden = true; stopB.hidden = true; pauseB.hidden = true; resumeB.hidden = true; dot.hidden = true;
        if (opts.onChange) opts.onChange(file);
      };
      mr.start(); state = 'recording'; show();
      tick = setInterval(() => { if (elapsed() >= maxSec) stopB.click(); else show(); }, 500);
    });
    pauseB.addEventListener('click', () => { if (mr && mr.state === 'recording') { mr.pause(); base = elapsed(); state = 'paused'; show(); } });
    resumeB.addEventListener('click', () => { if (mr && mr.state === 'paused') { mr.resume(); seg = Date.now(); state = 'recording'; show(); } });
    stopB.addEventListener('click', () => { base = elapsed(); if (mr && mr.state !== 'inactive') mr.stop(); clearInterval(tick); timeEl.textContent = fmtTime(Math.min(base, maxSec)); });
    function reset() {
      if (mr && mr.state !== 'inactive') { mr.onstop = null; try { mr.stop(); } catch (e) {} }
      release(); file = null; chunks = []; base = 0; state = 'idle'; if (url) { URL.revokeObjectURL(url); url = null; } audio.removeAttribute('src'); play.hidden = true; msg.textContent = ''; show();
      if (opts.onChange) opts.onChange(null);
    }
    $('.rec-del').addEventListener('click', reset);
    show();
    return {getFile: () => file, isBusy: () => state !== 'idle', reset};
  }

  // ------------------------------------------------------------------ file picker with previews and validation
  const KIND_LIMITS = {image: 8, audio: 15, video: 100};
  const TYPE_OK = {image: ['image/jpeg', 'image/png', 'image/webp', 'image/gif'], audio: ['audio/webm', 'audio/ogg', 'audio/mp4', 'audio/mpeg', 'audio/wav', 'audio/x-wav', 'audio/x-m4a'], video: ['video/mp4', 'video/webm', 'video/quicktime']};
  function createFilePicker(root, opts = {}) {
    const kinds = opts.kinds || ['image'], max = opts.max || 6, accept = kinds.map(k => k + '/*').join(',');
    let files = [];
    root.innerHTML = `<div class="picker"><label class="picker-drop"><input type="file" multiple accept="${accept}" hidden><span>＋ ${esc(opts.label || 'Add files')}</span><small>${kinds.map(k => k + 's up to ' + KIND_LIMITS[k] + ' MB').join(' · ')} · max ${max} files</small></label><div class="picker-grid"></div><p class="tiny picker-msg" role="alert"></p></div>`;
    const input = root.querySelector('input'), grid = root.querySelector('.picker-grid'), msg = root.querySelector('.picker-msg');
    const kindOf = f => (f.type || '').split('/')[0];
    function render() {
      grid.innerHTML = '';
      files.forEach((f, i) => {
        const k = kindOf(f), u = URL.createObjectURL(f), card = document.createElement('div'); card.className = 'picker-item';
        card.innerHTML = (k === 'image' ? `<img src="${u}" alt="">` : k === 'video' ? `<video src="${u}" muted></video>` : `<div class="picker-icon">🎙️</div>`) + `<small>${esc(f.name.slice(0, 22))}<br>${fmtSize(f.size)}</small><button type="button" class="picker-x" aria-label="Remove ${esc(f.name)}">✕</button>`;
        card.querySelector('.picker-x').addEventListener('click', () => { files.splice(i, 1); render(); if (opts.onChange) opts.onChange(files); });
        grid.appendChild(card);
      });
    }
    input.addEventListener('change', () => {
      const problems = [];
      for (const f of input.files) {
        const k = kindOf(f);
        if (!kinds.includes(k) || !TYPE_OK[k].includes(f.type)) problems.push(`“${f.name}” is not a supported file type.`);
        else if (f.size > KIND_LIMITS[k] * 1048576) problems.push(`“${f.name}” is larger than ${KIND_LIMITS[k]} MB.`);
        else if (files.length >= max) problems.push(`You can add up to ${max} files.`);
        else files.push(f);
      }
      msg.textContent = [...new Set(problems)].join(' '); input.value = ''; render(); if (opts.onChange) opts.onChange(files);
    });
    return {getFiles: () => files.slice(), reset() { files = []; msg.textContent = ''; render(); }};
  }

  window.Solvo = {esc, md, get, post, postForm, toast, when, parseDate, fmtSize, mediaHtml, createRecorder, createFilePicker};
})();
