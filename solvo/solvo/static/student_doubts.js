// Student dashboard: multimedia doubt form, My doubts, assessments (MCQ pop-up), understanding feedback, classmates' doubts.
(() => {
  const {esc, md, get, post, postForm, toast, when, mediaHtml, createRecorder, createFilePicker} = Solvo;
  const $ = id => document.getElementById(id);
  const setCredits = n => document.querySelectorAll('.credit-val').forEach(el => el.textContent = n);
  const STATUS_CLASS = {'Pending': 'pending', 'Answered': 'answered', 'Resolved': 'resolved', 'Needs Details': 'review', 'Follow-up': 'review'};
  const FEEDBACK = [['understood', 'I have understood the concept clearly.'], ['partial', 'I have partially understood the explanation.'],
                    ['examples', 'I would benefit from additional examples.'], ['clarification', 'I require further clarification.']];

  // ------------------------------------------------------------ submit form with images + voice
  const form = $('doubtForm');
  if (form) {
    const picker = createFilePicker($('imgPicker'), {kinds: ['image'], max: 6, label: 'Add photos or images'});
    const rec = createRecorder($('voiceRec'));
    const prog = $('upProg'), upWrap = $('upWrap'), upText = $('upText'), btn = $('doubtSubmit');
    form.addEventListener('submit', async e => {
      e.preventDefault();
      if (rec.isBusy()) { toast('Please stop the recording before submitting.', 'warn'); return; }
      const fd = new FormData();
      fd.append('subject_id', form.subject_id.value); fd.append('question', form.question.value.trim());
      fd.append('identity_mode', form.identity_mode.value);
      picker.getFiles().forEach(f => fd.append('images', f, f.name));
      const v = rec.getFile(); if (v) fd.append('voice', v, v.name);
      btn.disabled = true; btn.textContent = 'Submitting…'; upWrap.hidden = false; prog.value = 0; upText.textContent = 'Uploading…';
      const r = await postForm('/api/doubt/submit', fd, p => { prog.value = p; upText.textContent = p < 100 ? `Uploading… ${p}%` : 'Checking your doubt…'; });
      btn.disabled = false; btn.textContent = 'Check & submit doubt →'; upWrap.hidden = true;
      if (!r.ok) { toast(r.data.error || 'Your doubt could not be submitted.', 'err'); return; }
      toast(r.data.message || 'Doubt submitted.', 'ok'); setCredits(r.data.credits);
      form.question.value = ''; picker.reset(); rec.reset(); loadDoubts();
    });
  }

  // ------------------------------------------------------------ My doubts
  const list = $('doubtList'), sigs = new Map();
  const statusPill = s => `<span class="pill ${STATUS_CLASS[s] || 'pending'}">${esc(s)}</span>`;

  function prereqHtml(ps) {
    if (!ps || !ps.length) return '';
    return '<ul class="prereq">' + ps.map(p => `<li class="${p.ok ? 'ok' : (p.ok === false ? 'gap' : 'assumed')}">${p.ok ? '✅' : (p.ok === false ? '⚠️' : '📘')} ${esc(p.prerequisite)}</li>`).join('') + '</ul>';
  }

  function cardBody(d) {
    let h = `<div class="doubt-top"><b>${esc(d.subject)}</b>${statusPill(d.status)}</div><p>${esc(d.question)}</p>${mediaHtml(d.attachments)}`;
    h += `<div class="chips"><span class="chip">${esc(d.classification)}</span>${d.matched_topic ? `<span class="chip">${esc(d.matched_topic)}</span>` : ''}<span class="chip">${d.identity_mode === 'anonymous' ? '🕊️ Anonymous' : '👤 Name shown'}</span><span class="chip">${esc(when(d.created_at))}</span>${d.credits ? `<span class="chip gold">+${d.credits} credits</span>` : ''}</div>`;
    h += prereqHtml(d.prerequisites);
    d.responses.forEach(r => {
      h += `<div class="reply"><small>💬 Teacher's response · ${esc(when(r.created_at))}</small>${r.text ? `<p>${md(r.text)}</p>` : ''}${mediaHtml(r.attachments)}</div>`;
    });
    d.followups.forEach(f => { h += `<div class="reply mine"><small>Your follow-up · ${esc(when(f.at))}</small><p>${md(f.message)}</p></div>`; });
    if (d.status === 'Needs Details') h += '<p class="hint">Your teacher asked for more details. Please use “Ask a follow-up” below.</p>';
    if (d.status === 'Follow-up') h += '<p class="hint">Your request for further clarification has been sent. Your teacher will respond soon.</p>';
    if (d.assessment) {
      const a = d.assessment;
      h += a.state === 'completed' ? `<div class="assess-line ${a.is_correct ? 'good' : 'warn'}"><b>${esc(a.label)}</b> <button type="button" class="link-btn" data-open-assess="${a.id}">View result</button></div>`
        : a.state === 'pending' ? `<div class="assess-line"><b>📝 A concept check is ready.</b> <button type="button" class="btn btn-small" data-open-assess="${a.id}">Answer the MCQ</button></div>`
        : '<div class="assess-line"><small>The concept check for this doubt is closed.</small></div>';
    }
    if (d.show_feedback) {
      h += `<div class="feedback"><b>How well did you understand the explanation?</b><div class="fb-options">` +
        FEEDBACK.map(([k, t]) => `<button type="button" class="fb ${d.feedback && d.feedback.choice === k ? 'sel' : ''}" data-fb="${k}">${esc(t)}</button>`).join('') + '</div>' +
        (d.feedback ? '<small class="muted">You can update your feedback at any time.</small>' : '') + '</div>';
    }
    if (d.can_follow_up) h += `<div class="followup"><button type="button" class="link-btn" data-fu-toggle>💭 Ask a follow-up</button><div class="fu-box" hidden><textarea rows="2" maxlength="1000" placeholder="Explain what is still unclear…"></textarea><button type="button" class="btn btn-small" data-fu-send>Send follow-up</button></div></div>`;
    return h;
  }

  function sig(d) { return JSON.stringify([d.status, d.responses.length, d.followups.length, d.assessment && [d.assessment.state, d.assessment.is_correct], d.feedback && d.feedback.choice, d.show_feedback, d.credits]); }

  async function loadDoubts() {
    const {ok, data} = await get('/api/my-doubts');
    if (!ok) { if (!sigs.size) list.innerHTML = '<p class="muted">Your doubts could not be loaded. Please refresh the page.</p>'; return; }
    setCredits(data.credits);
    if (!data.doubts.length) { sigs.clear(); list.innerHTML = '<p class="muted">You have not submitted any doubts yet. Chat with the assistant or use “Submit a doubt directly” to get started.</p>'; return; }
    if (!sigs.size) list.innerHTML = '';
    const ids = data.doubts.map(d => String(d.id));
    [...list.querySelectorAll('.doubt')].forEach(el => { if (!ids.includes(el.dataset.id)) { el.remove(); sigs.delete(el.dataset.id); } });
    let prev = null;
    data.doubts.forEach(d => {
      let el = list.querySelector(`.doubt[data-id="${d.id}"]`);
      if (!el) { el = document.createElement('article'); el.className = 'doubt'; el.dataset.id = d.id; list.insertBefore(el, prev ? prev.nextSibling : list.firstChild); }
      if (sigs.get(String(d.id)) !== sig(d)) { el.innerHTML = cardBody(d); sigs.set(String(d.id), sig(d)); }
      prev = el;
    });
  }

  list.addEventListener('click', async e => {
    const card = e.target.closest('.doubt'); if (!card) return;
    const did = card.dataset.id;
    const open = e.target.closest('[data-open-assess]'); if (open) { openAssessment(open.dataset.openAssess); return; }
    const fb = e.target.closest('[data-fb]');
    if (fb) { fb.disabled = true; const r = await post(`/api/doubt/${did}/feedback`, {choice: fb.dataset.fb});
      if (!r.ok) toast(r.data.error || 'Your feedback could not be saved.', 'err'); else toast('Thank you. Your feedback was sent to your teacher.'); loadDoubts(); return; }
    if (e.target.closest('[data-fu-toggle]')) { card.querySelector('.fu-box').hidden = !card.querySelector('.fu-box').hidden; return; }
    const fu = e.target.closest('[data-fu-send]');
    if (fu) { const ta = card.querySelector('.fu-box textarea'); fu.disabled = true;
      const r = await post(`/api/doubt/${did}/clarify`, {message: ta.value});
      fu.disabled = false;
      if (!r.ok) { toast(r.data.error || 'Your follow-up could not be sent.', 'err'); return; }
      toast(r.data.earned ? `Follow-up sent. You earned ${r.data.earned} credits.` : 'Follow-up sent to your teacher.'); setCredits(r.data.credits); loadDoubts(); }
  });

  // ------------------------------------------------------------ assessments + MCQ modal
  const aList = $('assessList'), modal = $('assessModal'), body = $('amBody');
  const stateLabel = a => a.state === 'completed' ? `<span class="pill ${a.is_correct ? 'resolved' : 'review'}">${esc(a.label)}</span>` : a.state === 'pending' ? '<span class="pill pending">Pending</span>' : '<span class="pill">Closed</span>';

  async function loadAssessments(autoOpen) {
    const {ok, data} = await get('/api/assessments');
    if (!ok) { aList.innerHTML = '<p class="muted">Assessments could not be loaded.</p>'; return; }
    const items = data.assessments;
    if (!items.length) { aList.innerHTML = '<p class="muted">No assessments yet. When your teacher publishes a concept check, it will appear here.</p>'; return; }
    aList.innerHTML = items.map(a => `<div class="assess-row"><div><b>${esc(a.topic || a.subject)}</b> <small class="muted">${esc(a.subject)}${a.unit ? ' · ' + esc(a.unit) : ''}</small><br><span class="small">${esc(a.question.slice(0, 120))}${a.question.length > 120 ? '…' : ''}</span>${a.deadline && a.state === 'pending' ? `<br><small class="muted">Due ${esc(when(a.deadline))}</small>` : ''}</div><div>${stateLabel(a)} <button type="button" class="btn btn-small ${a.state === 'pending' ? '' : 'btn-light'}" data-open-assess="${a.id}">${a.state === 'pending' ? 'Start' : 'View'}</button></div></div>`).join('');
    if (autoOpen) {
      const p = items.find(a => a.state === 'pending' && !sessionStorage.getItem('solvo_seen_' + a.id));
      if (p && modal.hidden) { sessionStorage.setItem('solvo_seen_' + p.id, '1'); openAssessment(p.id); }
    }
  }
  aList.addEventListener('click', e => { const b = e.target.closest('[data-open-assess]'); if (b) openAssessment(b.dataset.openAssess); });

  function resultHtml(a, r, earned) {
    const good = r.is_correct;
    return `<div class="am-result ${good ? 'good' : 'warn'}"><h3>${good ? '✅' : '🔎'} ${esc(r.label)}</h3>${earned ? `<p class="gold-text">⭐ +${earned} credits earned</p>` : ''}</div>
      <ul class="am-options">${a.options.map(o => `<li class="${o.id === r.correct_option_id ? 'correct' : (o.id === r.selected_option_id ? 'wrong' : '')}">${o.id === r.correct_option_id ? '✓ ' : (o.id === r.selected_option_id ? '✗ ' : '')}${esc(o.text)}${o.id === r.selected_option_id ? ' <small>(your answer)</small>' : ''}</li>`).join('')}</ul>
      ${r.explanation ? `<div class="am-expl"><b>Explanation</b><p>${md(r.explanation)}</p></div>` : ''}
      ${good ? '' : '<button type="button" class="btn" id="amClarify">Request further clarification</button>'}`;
  }

  async function openAssessment(id) {
    body.innerHTML = '<p class="muted">Loading assessment…</p>'; modal.hidden = false; document.body.classList.add('modal-open');
    const {ok, data: a} = await get(`/api/assessments/${id}`);
    if (!ok) { body.innerHTML = `<p>${esc(a.error || 'This assessment could not be loaded.')}</p>`; return; }
    const head = `<span class="eyebrow">${esc(a.subject)}${a.unit ? ' · ' + esc(a.unit) : ''}</span><h2 id="amTitle">${esc(a.topic || 'Concept check')}</h2><p class="am-q">${esc(a.question)}</p>`;
    if (a.result) { body.innerHTML = head + resultHtml(a, a.result, 0); wireClarify(a.id); return; }
    if (a.state === 'expired') { body.innerHTML = head + '<p class="hint">This assessment is closed and can no longer be answered.</p>'; return; }
    body.innerHTML = head + `<form id="amForm"><div class="am-choices">${a.options.map(o => `<label class="am-choice"><input type="radio" name="opt" value="${o.id}"> <span>${esc(o.text)}</span></label>`).join('')}</div>${a.deadline ? `<p class="tiny">Due ${esc(when(a.deadline))}</p>` : ''}<p class="tiny">You can submit once. Correct answers earn +5 credits; incorrect answers carry no penalty.</p><button class="btn" type="submit" id="amSubmit">Submit answer</button></form>`;
    $('amForm').addEventListener('submit', async e => {
      e.preventDefault(); const sel = body.querySelector('input[name=opt]:checked');
      if (!sel) { toast('Please select an answer.', 'warn'); return; }
      $('amSubmit').disabled = true;
      const r = await post(`/api/assessments/${a.id}/submit`, {option_id: Number(sel.value)});
      if (!r.ok) { toast(r.data.error || 'Your answer could not be submitted.', 'err'); $('amSubmit').disabled = false; return; }
      setCredits(r.data.credits);
      body.innerHTML = head + resultHtml(a, {is_correct: r.data.is_correct, label: r.data.label, correct_option_id: r.data.correct_option_id, selected_option_id: Number(sel.value), explanation: r.data.explanation}, r.data.earned);
      wireClarify(a.id); loadAssessments(false); loadDoubts();
    });
  }
  function wireClarify(id) {
    const b = $('amClarify'); if (!b) return;
    b.addEventListener('click', async () => { b.disabled = true; const r = await post(`/api/assessments/${id}/clarify`, {});
      if (r.ok) { b.outerHTML = '<p class="hint">Your request has been sent. Your teacher will follow up with you.</p>'; loadDoubts(); } else { b.disabled = false; toast(r.data.error || 'The request could not be sent.', 'err'); } });
  }
  const closeModal = () => { modal.hidden = true; document.body.classList.remove('modal-open'); };
  $('amClose').addEventListener('click', closeModal);
  modal.addEventListener('click', e => { if (e.target === modal) closeModal(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !modal.hidden) closeModal(); });

  // ------------------------------------------------------------ classmates' doubts
  const cd = $('classDoubts'), subSel = document.getElementById('subjectSelect');
  async function loadClass() {
    if (!subSel || !subSel.value) { cd.innerHTML = '<p class="muted">Choose a subject to see classmates\' doubts.</p>'; return; }
    const {ok, data} = await get(`/api/class-doubts?subject_id=${subSel.value}`);
    if (!ok) { cd.innerHTML = '<p class="muted">Could not load classmates\' doubts.</p>'; return; }
    cd.innerHTML = data.doubts.length ? data.doubts.map(d => `<div class="assess-row"><div><span class="small">${esc(d.question)}</span>${d.topic ? `<br><small class="muted">${esc(d.topic)}</small>` : ''}<br><small class="muted">${d.supports} student${d.supports === 1 ? '' : 's'} share this doubt</small></div><button type="button" class="btn btn-small btn-light" data-support="${d.id}">🙋 I have the same doubt</button></div>`).join('')
      : '<p class="muted">No classmates\' doubts to show for this subject right now.</p>';
  }
  cd.addEventListener('click', async e => {
    const b = e.target.closest('[data-support]'); if (!b) return; b.disabled = true;
    const r = await post(`/api/doubt/${b.dataset.support}/support`, {});
    toast(r.data.message || r.data.error || 'Done.', r.data.ok ? 'ok' : 'warn');
    if (r.data.credits !== undefined) setCredits(r.data.credits); loadClass();
  });
  if (subSel) subSel.addEventListener('change', () => { loadClass(); const fs = $('formSubject'); if (fs && subSel.value) fs.value = subSel.value; });

  const refresh = () => { loadDoubts(); loadAssessments(true); };
  document.addEventListener('solvo:notifications', refresh);
  document.addEventListener('solvo:refresh', refresh);
  document.addEventListener('solvo:goto', e => { if (e.detail === 'assessments') loadAssessments(true); });
  refresh();
})();
