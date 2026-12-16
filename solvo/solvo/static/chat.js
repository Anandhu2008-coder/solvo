// AI study assistant: talks to /api/chat and shows the syllabus validation under every answer.
(() => {
  const select = document.getElementById('subjectSelect');
  const log = document.getElementById('chatLog');
  const input = document.getElementById('chatInput');
  const sendBtn = document.getElementById('chatSend');
  const clearBtn = document.getElementById('chatClear');
  if (!select || !log) return;

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  // Tiny, safe markdown: input is escaped first, then **bold**, `code` and line breaks are added.
  const md = s => esc(s).replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/\n/g,'<br>');
  const STATUS = {completed:'Already taught', current:'Teaching now', planned_week:'Planned this week', planned_later:'Planned for later', planned:'Planned', not_started:'Not yet taught', untracked:'Progress not entered', assumed:'Assumed prior knowledge'};
  let busy = false;

  const scroll = () => { log.scrollTop = log.scrollHeight; };
  const identity = () => (document.querySelector('input[name="chat_identity"]:checked') || {}).value || 'anonymous';
  const post = (url, body) => fetch(url, {method:'POST', headers:{'Content-Type':'application/json','X-Requested-With':'solvo'}, body: JSON.stringify(body)})
        .then(async r => ({ok:r.ok, status:r.status, data: await r.json().catch(() => ({}))}));

  function badgeClass(a) {
    if (a.classification.startsWith('Outside')) return 'out';
    if (a.classification.startsWith('Needs')) return 'review';
    return {completed:'ok', current:'now', planned_week:'soon', planned_later:'soon', planned:'soon', not_started:'soon'}[a.topic_status] || 'review';
  }

  function validationHtml(a) {
    let h = `<div class="check"><div class="check-title">📋 Syllabus check <span class="mode-pill ${a.mode==='ai'?'on':'off'}">${a.mode==='ai'?'Claude':'Offline matcher'}</span></div>`;
    h += `<span class="badge ${badgeClass(a)}">${esc(a.classification)}</span>`;
    if (a.matched_topics && a.matched_topics.length)
      h += `<div class="check-row">Topic: <b>${a.matched_topics.map(esc).join(', ')}</b>${a.topic_status ? ` <small>· ${STATUS[a.topic_status]||''}</small>` : ''}</div>`;
    if (a.prerequisites && a.prerequisites.length) {
      h += '<div class="check-row">Prerequisites:</div><ul class="prereq">' + a.prerequisites.map(p =>
        `<li class="${p.ok ? 'ok' : (p.ok === false ? 'gap' : 'assumed')}">${p.ok ? '✅' : (p.ok === false ? '⚠️' : '📘')} <b>${esc(p.prerequisite)}</b> <small>${STATUS[p.status]||esc(p.status)}</small></li>`).join('') + '</ul>';
      if (a.prereq_gaps) h += `<div class="gap-note">Your teacher hasn't finished ${a.prereq_gaps} prerequisite${a.prereq_gaps>1?'s':''} yet — revise them first for the best understanding.</div>`;
    }
    if (a.warning) h += `<div class="tiny">${esc(a.warning)}</div>`;
    return h + '</div>';
  }

  function sendButton(id, a, submitted) {
    if (submitted) return '<div class="sent">✓ Sent to your teacher</div>';
    if (!a.submittable) return '';
    return `<button class="btn btn-small btn-light send-teacher" data-id="${id}" type="button">📨 Send to my teacher${a.credit_eligible ? ' (+5 credits)' : ''}</button>`;
  }

  function addMessage(role, text, extra) {
    const empty = log.querySelector('.chat-empty'); if (empty) empty.remove();
    const wrap = document.createElement('div'); wrap.className = 'msg ' + (role === 'user' ? 'user' : 'bot');
    wrap.innerHTML = `<div class="bubble-msg">${md(text)}</div>`;
    if (extra && extra.analysis) {
      wrap.insertAdjacentHTML('beforeend', validationHtml(extra.analysis));
      wrap.insertAdjacentHTML('beforeend', `<div class="actions">${sendButton(extra.id, extra.analysis, extra.submitted)}</div>`);
    }
    log.appendChild(wrap);
    // Long answers: show the START of a new bot reply; user messages scroll to the bottom.
    if (role === 'user') scroll(); else log.scrollTop = Math.max(0, wrap.offsetTop - log.offsetTop - 8);
    return wrap;
  }

  function setReady() {
    const on = !!select.value;
    input.disabled = sendBtn.disabled = !on || busy;
    clearBtn.hidden = !on;
    if (on && !busy) input.focus();
  }

  async function loadHistory() {
    log.innerHTML = '';
    if (!select.value) { log.innerHTML = '<div class="chat-empty">Choose a subject to start chatting 👆</div>'; setReady(); return; }
    try {
      const r = await fetch(`/api/chat/history?subject_id=${select.value}`); const d = await r.json();
      if (!d.messages.length) {
        log.innerHTML = '<div class="chat-empty">Hi! 👋 Ask me anything about this subject. I\'ll check it against the syllabus and what your teacher has covered.</div>';
      }
      d.messages.forEach(m => addMessage(m.role, m.content, m.role === 'assistant' ? {id:m.id, analysis:m.analysis, submitted:m.submitted} : null));
    } catch (e) { log.innerHTML = '<div class="chat-empty">Could not load the conversation.</div>'; }
    setReady();
  }

  async function send() {
    const text = input.value.trim();
    if (!text || busy || !select.value) return;
    busy = true; setReady(); input.value = '';
    addMessage('user', text);
    const typing = document.createElement('div'); typing.className = 'msg bot';
    typing.innerHTML = '<div class="bubble-msg typing"><span></span><span></span><span></span></div>';
    log.appendChild(typing); scroll();
    try {
      const {ok, data} = await post('/api/chat', {subject_id: select.value, message: text});
      typing.remove();
      if (!ok) addMessage('assistant', '⚠️ ' + (data.error || 'Something went wrong. Please try again.'));
      else addMessage('assistant', data.reply, {id: data.id, analysis: data.analysis, submitted: false});
    } catch (e) {
      typing.remove(); addMessage('assistant', '⚠️ Could not reach the server. Check your connection and try again.');
    }
    busy = false; setReady();
  }

  log.addEventListener('click', async e => {
    const btn = e.target.closest('.send-teacher'); if (!btn) return;
    btn.disabled = true; btn.textContent = 'Sending…';
    const {ok, data} = await post(`/api/chat/${btn.dataset.id}/submit`, {identity_mode: identity()});
    if (!ok) { btn.disabled = false; btn.textContent = '📨 Send to my teacher'; alert(data.error || 'Could not send.'); return; }
    btn.parentElement.innerHTML = `<div class="sent">✓ Sent to your teacher${data.earned ? ` · +${data.earned} credits ⭐` : ''}</div>`;
    document.querySelectorAll('.credit-val').forEach(el => el.textContent = data.credits);
    document.dispatchEvent(new CustomEvent('solvo:refresh'));
  });

  sendBtn.addEventListener('click', send);
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
  select.addEventListener('change', loadHistory);
  clearBtn.addEventListener('click', async () => {
    if (!confirm('Delete this conversation? Doubts already sent to your teacher are not affected.')) return;
    await post('/api/chat/clear', {subject_id: select.value}); loadHistory();
  });
  setReady();
})();
