// Teacher dashboard: tabs, teaching progress (starts empty), weekly planner, syllabus file import.
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const opt = (v, label, cur) => `<option value="${v}" ${cur === v ? 'selected' : ''}>${label}</option>`;

  // ---- tabs (also reachable through notification links: #inbox / #assessments)
  const tabs = document.querySelectorAll('.tab');
  function showTab(name) {
    tabs.forEach(t => t.classList.toggle('active', t.dataset.tab === name));
    document.querySelectorAll('.tabpane').forEach(p => p.hidden = p.id !== 'tab-' + name);
    document.dispatchEvent(new CustomEvent('solvo:tab', {detail: name}));
  }
  tabs.forEach(t => t.addEventListener('click', () => showTab(t.dataset.tab)));
  document.addEventListener('solvo:goto', e => { if (e.detail === 'inbox') showTab('inbox'); if (e.detail === 'assessments') showTab('assess'); });
  window.solvoShowTab = showTab;

  // ---- syllabus file -> textarea
  const file = document.getElementById('syllabusFile');
  if (file) file.addEventListener('change', async () => {
    const f = file.files[0]; if (!f) return;
    if (f.size > 200000) { alert('Please choose a syllabus file smaller than 200 KB.'); file.value = ''; return; }
    const txt = (await f.text()).replace(/\r/g, '').split('\n').map(l => l.replace(/^[\s\-•*\d.)]+/, '').replace(/,(?=[^,]*$)/, f.name.endsWith('.csv') ? ' | ' : ',').trim()).filter(Boolean).join('\n');
    document.getElementById('topicsText').value = txt;
  });

  const goAdd = document.getElementById('goAddSubject');
  if (goAdd) goAdd.addEventListener('click', () => document.getElementById('topicsText').scrollIntoView({behavior: 'smooth', block: 'center'}));

  // ---- teaching progress per subject: empty state until the teacher enters progress
  document.querySelectorAll('.progress-box').forEach(async box => {
    const sid = box.dataset.subject, form = box.querySelector('.progress-form'), empty = box.querySelector('.progress-empty'), load = box.querySelector('.topic-load'), stats = box.querySelector('.progress-stats');
    const show = () => { empty.hidden = true; form.hidden = false; };
    box.querySelector('.show-progress').addEventListener('click', show);
    try {
      const res = await fetch(`/api/subject/${sid}/topics`); const data = await res.json();
      load.innerHTML = data.topics.map(t => `<div class="topic-block"><label class="topic-row">${esc(t.title)}<select name="topic_${t.id}">` +
        opt('', 'Not set', t.status) + opt('not_started', 'Not Started', t.status) + opt('current', 'Currently Teaching', t.status) + opt('completed', 'Completed', t.status) +
        opt('planned_week', 'Planned for This Week', t.status) + opt('planned_later', 'Planned for Later', t.status) +
        `</select></label><input class="prereq-input" name="prereq_${t.id}" value="${esc(t.prerequisites)}" maxlength="300" placeholder="Prerequisites (comma-separated)" aria-label="Prerequisites for ${esc(t.title)}"></div>`).join('');
      if (data.progress_entered) {
        const c = k => data.topics.filter(t => t.status === k).length;
        stats.innerHTML = `Completed ${c('completed')} · Currently teaching ${c('current')} · Planned this week ${c('planned_week')} · Planned for later ${c('planned_later')} · Not started ${c('not_started')} of ${data.topics.length} topics`;
        form.hidden = false; empty.hidden = true;
      } else { form.hidden = true; empty.hidden = false; }
    } catch (e) { load.textContent = 'Could not load topics.'; }
  });

  // ---- weekly planner
  const planList = document.getElementById('planList'), planEmpty = document.getElementById('planEmpty');
  async function loadPlan() {
    const r = await fetch('/api/teacher/plan'); const d = await r.json(); const e = d.entries || [];
    planEmpty.hidden = e.length > 0;
    planList.innerHTML = e.length ? '<ul class="plan">' + e.map(p => `<li><b>${esc(new Date(p.plan_date + 'T00:00').toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'}))}</b> · ${esc(p.subject)} — ${esc(p.topic)}${p.note ? ` <small class="muted">(${esc(p.note)})</small>` : ''} <button type="button" class="link-btn" data-del="${p.id}">Remove</button></li>`).join('') + '</ul>' : '';
  }
  planList.addEventListener('click', async ev => {
    const b = ev.target.closest('[data-del]'); if (!b) return;
    await fetch(`/api/teacher/plan/${b.dataset.del}/delete`, {method: 'POST', headers: {'X-Requested-With': 'solvo'}}); loadPlan();
  });
  const pf = document.getElementById('planForm');
  if (pf) {
    const ps = document.getElementById('planSubject'), pt = document.getElementById('planTopic');
    ps.addEventListener('change', async () => {
      pt.innerHTML = '<option value="">Choose a topic</option>';
      if (!ps.value) return;
      const d = await (await fetch(`/api/subject/${ps.value}/topics`)).json();
      pt.innerHTML += d.topics.map(t => `<option value="${t.id}">${esc(t.title)}</option>`).join('');
    });
    pf.addEventListener('submit', async ev => {
      ev.preventDefault();
      const r = await fetch('/api/teacher/plan', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Requested-With': 'solvo'},
        body: JSON.stringify({subject_id: ps.value, topic_id: pt.value, plan_date: document.getElementById('planDate').value, note: document.getElementById('planNote').value})});
      const d = await r.json();
      if (!r.ok) { Solvo.toast(d.error || 'Could not add to the planner.', 'err'); return; }
      Solvo.toast('Added to your weekly planner.'); document.getElementById('planNote').value = ''; loadPlan();
    });
  }
  loadPlan();
})();
