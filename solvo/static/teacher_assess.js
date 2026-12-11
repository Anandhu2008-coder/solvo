// Concept Understanding Assessments: review AI drafts, create MCQs, publish, view results.
(() => {
  const {esc, get, post, toast, when, parseDate} = Solvo;
  const $ = id => document.getElementById(id);
  const listEl = $('assessList'), ed = $('assessEditor'), optsEl = $('aeOptions');
  let editingId = null, optCount = 0, openId = null;
  const PILL = {draft: 'pending', published: 'resolved', closed: ''};

  const toLocalInput = iso => { const d = parseDate(iso); if (!d) return ''; const p = n => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };

  function addOption(text = '', correct = false) {
    if (optCount >= 6) return;
    const i = optCount++;
    const row = document.createElement('div'); row.className = 'opt-row';
    row.innerHTML = `<input type="radio" name="aeCorrect" value="${i}" ${correct ? 'checked' : ''} aria-label="Mark option ${i + 1} as correct"><input type="text" class="ae-opt" maxlength="300" placeholder="Option ${String.fromCharCode(65 + i)}" value="${esc(text)}"><button type="button" class="link-btn opt-del" aria-label="Remove option">✕</button>`;
    row.querySelector('.opt-del').addEventListener('click', () => { if (optsEl.children.length > 2) { row.remove(); renumber(); } else toast('At least two options are required.', 'warn'); });
    optsEl.appendChild(row); renumber();
  }
  function renumber() { optCount = optsEl.children.length; [...optsEl.children].forEach((r, i) => { r.querySelector('input[type=radio]').value = i; r.querySelector('.ae-opt').placeholder = 'Option ' + String.fromCharCode(65 + i); }); $('aeAddOpt').hidden = optCount >= 6; }

  async function loadSubjectData(sid, topic, doubtIds) {
    const tSel = $('aeTopic'), dBox = $('aeDoubts');
    if (!sid) { tSel.innerHTML = '<option value="">Choose a subject first</option>'; dBox.innerHTML = '<span class="muted small">Choose a subject to see its doubts.</span>'; return; }
    const d = await (await fetch(`/api/subject/${sid}/topics`)).json();
    tSel.innerHTML = '<option value="">General (no specific topic)</option>' + d.topics.map(t => `<option value="${esc(t.title)}">${esc(t.title)}</option>`).join('');
    if (topic) { if (![...tSel.options].some(o => o.value === topic)) tSel.insertAdjacentHTML('beforeend', `<option value="${esc(topic)}">${esc(topic)}</option>`); tSel.value = topic; }
    const ds = (window.SOLVO_DOUBTS || []).filter(x => String(x.subject_id) === String(sid));
    dBox.innerHTML = ds.length ? ds.map(x => `<label class="check-item"><input type="checkbox" value="${x.id}" ${doubtIds.includes(x.id) ? 'checked' : ''}> <span><b>${esc(x.student)}</b> · ${esc(x.question.slice(0, 90))}${x.question.length > 90 ? '…' : ''} <small class="muted">(${esc(x.status)})</small></span></label>`).join('')
      : '<span class="muted small">No doubts have been submitted for this subject yet.</span>';
  }

  async function openEditor(a) {
    editingId = a && a.id || null; ed.hidden = false; $('aeMsg').textContent = '';
    $('aeTitle').textContent = a && a.id ? 'Review & edit draft assessment' : 'Create assessment';
    $('aeSubject').value = a ? a.subject_id || '' : ''; $('aeUnit').value = a ? a.unit || '' : '';
    $('aeQuestion').value = a ? a.question || '' : ''; $('aeExplain').value = a ? a.explanation || '' : '';
    $('aeDeadline').value = a ? toLocalInput(a.deadline) : ''; $('aeAudience').value = a ? a.audience || 'askers' : 'askers';
    optsEl.innerHTML = ''; optCount = 0;
    const opts = a && a.options && a.options.length ? a.options : [{text: ''}, {text: ''}, {text: ''}, {text: ''}];
    opts.forEach(o => addOption(o.text, !!o.correct));
    await loadSubjectData($('aeSubject').value, a && a.topic_title, a && a.doubt_ids || []);
    ed.scrollIntoView({behavior: 'smooth'});
  }
  $('aeSubject').addEventListener('change', () => loadSubjectData($('aeSubject').value, '', []));
  $('aeAddOpt').addEventListener('click', () => addOption());
  $('aeCancel').addEventListener('click', () => { ed.hidden = true; });
  $('newAssess').addEventListener('click', () => openEditor(null));

  function payload(publish) {
    const sel = optsEl.querySelector('input[type=radio]:checked');
    return {id: editingId, publish, subject_id: $('aeSubject').value, unit: $('aeUnit').value, topic_title: $('aeTopic').value, question: $('aeQuestion').value,
      options: [...optsEl.querySelectorAll('.ae-opt')].map(i => i.value), correct_index: sel ? Number(sel.value) : null, explanation: $('aeExplain').value,
      deadline: $('aeDeadline').value ? new Date($('aeDeadline').value).toISOString() : null, audience: $('aeAudience').value,
      doubt_ids: [...$('aeDoubts').querySelectorAll('input:checked')].map(i => Number(i.value))};
  }
  async function save(publish) {
    $('aeMsg').textContent = 'Saving…';
    const r = await post('/api/teacher/assessments/save', payload(publish));
    if (!r.ok) { $('aeMsg').textContent = r.data.error || 'The assessment could not be saved.'; if (r.data.id) editingId = r.data.id; toast(r.data.error || 'Could not save.', 'err'); load(); return; }
    toast(publish ? 'Assessment published. Students have been notified.' : 'Draft saved.'); ed.hidden = true; load(); document.dispatchEvent(new CustomEvent('solvo:assessments-changed'));
  }
  $('aePublish').addEventListener('click', () => save(true));
  $('aeDraft').addEventListener('click', () => save(false));

  async function load() {
    const {ok, data} = await get('/api/teacher/assessments');
    if (!ok) { listEl.innerHTML = '<p class="muted">Assessments could not be loaded.</p>'; return; }
    if (!data.assessments.length) { listEl.innerHTML = '<p class="muted">No assessments yet. Resolve a doubt to get an AI-drafted MCQ for review, or create one yourself.</p>'; return; }
    listEl.innerHTML = data.assessments.map(a => `<div class="assess-card" data-id="${a.id}"><div class="row-between"><div><span class="pill ${PILL[a.status]}">${a.status === 'draft' ? (a.source === 'ai' ? 'AI draft · review needed' : 'Draft') : a.status === 'published' ? 'Published' : 'Closed'}</span> <b>${esc(a.topic || a.subject)}</b> <small class="muted">${esc(a.subject)}${a.unit ? ' · ' + esc(a.unit) : ''}</small></div><div class="btn-row">${a.status === 'draft' ? `<button class="btn btn-small" data-act="edit">Review &amp; publish</button><button class="link-btn" data-act="del">Delete</button>` : `<button class="btn btn-small btn-light" data-act="results">Results</button>${a.status === 'published' ? '<button class="link-btn" data-act="close">Close</button>' : ''}`}</div></div>
      <p class="small">${esc(a.question)}</p>${a.status !== 'draft' ? `<small class="muted">${a.attempts} of ${a.targets} responded · ${a.correct} Concept Understood · ${a.incorrect} Further Clarification Required${a.deadline ? ' · due ' + esc(when(a.deadline)) : ''}</small>` : ''}<div class="results" hidden></div></div>`).join('');
    if (openId) { const c = listEl.querySelector(`.assess-card[data-id="${openId}"]`); if (c) showResults(c, openId); }
  }

  async function showResults(card, id) {
    const box = card.querySelector('.results'); const {ok, data} = await get(`/api/teacher/assessments/${id}`); if (!ok) return;
    box.hidden = false; openId = id;
    box.innerHTML = '<div class="correct-line"><small>Options</small><ul>' + data.options.map(o => `<li class="${o.correct ? 'correct' : ''}">${o.correct ? '✓ ' : ''}${esc(o.text)}</li>`).join('') + '</ul></div>' +
      (data.results.length ? '<table class="tbl"><tr><th>Student</th><th>Answer</th><th>Outcome</th><th>Submitted</th></tr>' + data.results.map(r => `<tr><td>${esc(r.student)}</td><td>${esc(r.answer)}</td><td><span class="pill ${r.correct ? 'resolved' : 'review'}">${esc(r.outcome)}</span></td><td>${esc(when(r.at))}</td></tr>`).join('') + '</table>' : '<p class="muted small">No student has answered yet.</p>');
  }

  listEl.addEventListener('click', async e => {
    const b = e.target.closest('[data-act]'); if (!b) return; const card = b.closest('.assess-card'), id = card.dataset.id;
    if (b.dataset.act === 'edit') { const {ok, data} = await get(`/api/teacher/assessments/${id}`); if (ok) openEditor({...data, id: data.id}); }
    else if (b.dataset.act === 'results') { const r = card.querySelector('.results'); if (!r.hidden) { r.hidden = true; openId = null; } else showResults(card, id); }
    else if (b.dataset.act === 'close') { if (confirm('Close this assessment? Students will no longer be able to answer it.')) { await post(`/api/teacher/assessments/${id}/close`, {}); toast('Assessment closed.'); load(); } }
    else if (b.dataset.act === 'del') { if (confirm('Delete this draft?')) { const r = await post(`/api/teacher/assessments/${id}/delete`, {}); if (r.ok) toast('Draft deleted.'); else toast(r.data.error || 'Could not delete.', 'err'); load(); } }
  });

  document.addEventListener('solvo:open-assessment', async e => { const {ok, data} = await get(`/api/teacher/assessments/${e.detail}`); if (!ok) return; if (data.status === 'draft') openEditor(data); else { await load(); const c = listEl.querySelector(`.assess-card[data-id="${e.detail}"]`); if (c) { showResults(c, e.detail); c.scrollIntoView({behavior: 'smooth'}); } } });
  document.addEventListener('solvo:new-assessment', async e => { await openEditor(null); const d = e.detail; $('aeSubject').value = d.subject_id; await loadSubjectData(d.subject_id, d.topic, [d.doubt_id]); });
  document.addEventListener('solvo:assessments-changed', load);
  document.addEventListener('solvo:notifications', load);
  document.addEventListener('solvo:doubts-loaded', () => { if (!ed.hidden && $('aeSubject').value) { const ids = [...$('aeDoubts').querySelectorAll('input:checked')].map(i => Number(i.value)); loadSubjectData($('aeSubject').value, $('aeTopic').value, ids); } });
  setInterval(() => { if (!document.hidden) load(); }, 30000);
  load();
})();
