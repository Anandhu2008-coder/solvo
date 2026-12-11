// Teacher inbox: doubts (anonymity enforced by the server), multimedia responses, resolve + MCQ drafting.
(() => {
  const {esc, md, get, post, postForm, toast, when, mediaHtml, createRecorder, createFilePicker} = Solvo;
  const list = document.getElementById('inboxList'), filter = document.getElementById('inboxFilter');
  const sigs = new Map(); window.SOLVO_DOUBTS = [];
  const PILL = {'Pending': 'pending', 'Answered': 'answered', 'Resolved': 'resolved', 'Needs Details': 'review', 'Follow-up': 'review'};

  function body(d) {
    const a = d.analysis;
    let h = `<div class="doubt-top"><b>${esc(d.subject)}</b><span class="pill ${PILL[d.status] || 'pending'}">${esc(d.status)}</span></div>`;
    h += `<p>${esc(d.question)}</p>${mediaHtml(d.attachments)}<div class="chips"><span class="chip">${esc(d.classification)}</span>${d.matched_topic ? `<span class="chip">${esc(d.matched_topic)}</span>` : ''}<span class="chip">${d.anonymous ? '🕊️ ' : '👤 '}${esc(d.student)}</span><span class="chip">${esc(when(d.created_at))}</span></div>`;
    if (a && a.teacher_summary) h += `<div class="ai-box"><small>🤖 ${a.mode === 'ai' ? 'AI summary' : 'Offline summary'}</small><p>${esc(a.teacher_summary)}</p>${a.prereq_gaps ? `<small class="gap-note">⚠️ ${a.prereq_gaps} prerequisite${a.prereq_gaps > 1 ? 's' : ''} not yet covered</small>` : ''}</div>`;
    if (d.feedback) h += `<div class="assess-line ${d.feedback.choice === 'understood' ? 'good' : 'warn'}"><b>Student feedback:</b> ${esc(d.feedback.text)} <small class="muted">${esc(when(d.feedback.at))}</small></div>`;
    if (d.assessment) h += `<div class="assess-line"><b>MCQ:</b> ${d.assessment.status === 'draft' ? 'Draft awaiting your review' : esc(d.assessment.result || 'Published, not yet answered')}</div>`;
    d.followups.forEach(f => { h += `<div class="reply mine"><small>Student ${f.source === 'followup' ? 'follow-up' : f.source === 'mcq' ? 'requested clarification after the MCQ' : 'requested clarification'} · ${esc(when(f.at))}</small>${f.message ? `<p>${md(f.message)}</p>` : ''}</div>`; });
    d.responses.forEach(r => { h += `<div class="reply"><small>Your response (${esc(r.status || '')}) · ${esc(when(r.created_at))}</small>${r.text ? `<p>${md(r.text)}</p>` : ''}${mediaHtml(r.attachments)}</div>`; });
    if (d.status === 'Resolved') h += `<button type="button" class="link-btn" data-mcq="${d.id}">🧠 ${d.assessment ? 'Open the linked assessment' : 'Create an MCQ for this doubt'}</button>`;
    return h;
  }

  function formHtml(d) {
    return `<form class="resp-form"><b>Respond</b><textarea rows="3" maxlength="5000" placeholder="Write your explanation… (you can combine text with voice, images and video)"></textarea>
      <div class="media-block"><small class="muted">🎙️ Voice explanation</small><div class="r-rec"></div></div>
      <div class="media-block"><small class="muted">📎 Images, handwritten solutions, diagrams or video</small><div class="r-files"></div></div>
      <div class="resp-actions"><label class="inline">Status <select class="r-status"><option value="answered">Answered</option><option value="resolved">Resolved</option><option value="needs_details">Needs more details from the student</option></select></label><button class="btn btn-small r-send" type="submit">Send response</button></div>
      <div class="r-prog" hidden><progress max="100" value="0"></progress> <span class="tiny r-pt">Uploading…</span></div></form>`;
  }

  function mount(el, d) {
    const f = el.querySelector('.resp-form');
    const rec = createRecorder(f.querySelector('.r-rec')), pick = createFilePicker(f.querySelector('.r-files'), {kinds: ['image', 'video', 'audio'], max: 9, label: 'Add images, photos or video'});
    f.addEventListener('submit', async e => {
      e.preventDefault();
      if (rec.isBusy()) { toast('Please stop the recording before sending.', 'warn'); return; }
      const text = f.querySelector('textarea').value.trim(), v = rec.getFile(), files = pick.getFiles();
      if (!text && !v && !files.length) { toast('Add a written explanation or at least one attachment.', 'warn'); return; }
      const fd = new FormData(); fd.append('text', text); fd.append('status', f.querySelector('.r-status').value);
      files.forEach(x => fd.append('files', x, x.name)); if (v) fd.append('files', v, v.name);
      const btn = f.querySelector('.r-send'), pr = f.querySelector('.r-prog'), bar = pr.querySelector('progress'), pt = pr.querySelector('.r-pt');
      btn.disabled = true; pr.hidden = false; bar.value = 0;
      const r = await postForm(`/api/doubt/${d.id}/respond`, fd, p => { bar.value = p; pt.textContent = p < 100 ? `Uploading… ${p}%` : 'Saving…'; });
      btn.disabled = false; pr.hidden = true;
      if (!r.ok) { toast(r.data.error || 'Your response could not be sent.', 'err'); return; }
      toast('Response sent. The student has been notified.');
      f.querySelector('textarea').value = ''; rec.reset(); pick.reset();
      if (r.data.resolved) draftMcq(d.id);
      load();
    });
  }

  async function draftMcq(did) {
    toast('Drafting a concept-check MCQ for your review…', 'info');
    const r = await post(`/api/doubt/${did}/generate-mcq`, {});
    if (r.ok && r.data.ok) { toast(r.data.existing ? 'An assessment is already linked to this doubt.' : 'MCQ draft ready. Review it under Concept Understanding Assessments.'); document.dispatchEvent(new CustomEvent('solvo:assessments-changed')); }
    else toast((r.data && r.data.error) || 'The MCQ could not be drafted.', 'warn');
  }

  list.addEventListener('click', async e => {
    const b = e.target.closest('[data-mcq]'); if (!b) return;
    const d = window.SOLVO_DOUBTS.find(x => String(x.id) === b.dataset.mcq); if (!d) return;
    if (d.assessment) { window.solvoShowTab('assess'); document.dispatchEvent(new CustomEvent('solvo:open-assessment', {detail: d.assessment.id})); }
    else { window.solvoShowTab('assess'); document.dispatchEvent(new CustomEvent('solvo:new-assessment', {detail: {subject_id: d.subject_id, doubt_id: d.id, topic: d.matched_topic}})); }
  });

  async function load() {
    const {ok, data} = await get('/api/teacher/doubts');
    if (!ok) { if (!sigs.size) list.innerHTML = '<p class="muted">Doubts could not be loaded. Please refresh the page.</p>'; return; }
    window.SOLVO_DOUBTS = data.doubts; document.dispatchEvent(new CustomEvent('solvo:doubts-loaded'));
    const want = filter.value, shown = data.doubts.filter(d => !want || d.status === want);
    if (!shown.length) { sigs.clear(); list.innerHTML = `<p class="muted">${data.doubts.length ? 'No doubts match this filter.' : 'No student doubts yet. New doubts will appear here automatically.'}</p>`; return; }
    if (!sigs.size) list.innerHTML = '';
    const ids = shown.map(d => String(d.id));
    [...list.querySelectorAll('.doubt')].forEach(el => { if (!ids.includes(el.dataset.id)) { el.remove(); sigs.delete(el.dataset.id); } });
    let prev = null;
    shown.forEach(d => {
      let el = list.querySelector(`.doubt[data-id="${d.id}"]`);
      if (!el) {
        el = document.createElement('article'); el.className = 'doubt'; el.dataset.id = d.id;
        el.innerHTML = '<div class="d-body"></div><div class="d-form">' + formHtml(d) + '</div>';
        list.insertBefore(el, prev ? prev.nextSibling : list.firstChild); mount(el, d);
      }
      const s = JSON.stringify([d.status, d.responses.length, d.followups.length, d.feedback && d.feedback.choice, d.assessment]);
      if (sigs.get(String(d.id)) !== s) { el.querySelector('.d-body').innerHTML = body(d); sigs.set(String(d.id), s); }   // the response form is never re-rendered
      prev = el;
    });
  }
  filter.addEventListener('change', () => { sigs.clear(); list.innerHTML = ''; load(); });
  document.addEventListener('solvo:notifications', load);
  document.addEventListener('solvo:assessments-changed', load);
  setInterval(() => { if (!document.hidden) load(); }, 30000);
  load();
})();
