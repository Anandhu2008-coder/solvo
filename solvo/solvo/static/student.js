// Syllabus map: shows every topic, its teaching status and its prerequisites.
const select = document.getElementById('subjectSelect');
const STATUS_LABEL = {completed:'✅ completed', current:'📖 teaching now', planned_week:'📅 planned this week', planned_later:'🗓️ planned for later', planned:'📅 planned', not_started:'⏳ not started'};
function escapeHtml(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
async function loadSyllabusMap(){
  const box = document.getElementById('topicInfo'); if(!box) return;
  if(!select.value){box.textContent='Choose a subject to view its syllabus topics, prerequisites and teaching progress.';return;}
  try{
    const res = await fetch(`/api/subject/${select.value}/topics`); const data = await res.json();
    if(!res.ok) throw new Error(data.error||'Could not load');
    const note = data.subject.description ? `<p class="tiny">${escapeHtml(data.subject.description)}</p>` : '';
    box.innerHTML = note + (data.progress_entered ? '' : '<p class="tiny">Your teacher has not shared teaching progress for this subject yet. You can still ask about any syllabus topic.</p>') + '<ul class="syllabus">' + data.topics.map(t =>
      `<li><b>${escapeHtml(t.title)}</b> ${t.status ? `<small>${STATUS_LABEL[t.status]||escapeHtml(t.status)}</small>` : ''}` +
      (t.prerequisites ? `<br><small class="muted">needs: ${escapeHtml(t.prerequisites)}</small>` : '') + '</li>').join('') + '</ul>';
  }catch(e){box.textContent='Could not load the syllabus. Please refresh.';}
}
if(select) select.addEventListener('change', loadSyllabusMap);
