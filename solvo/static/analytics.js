// My Learning Analytics: real data from /api/analytics, drawn with Recharts (UMD build, no sample data).
(() => {
  const {esc, get} = Solvo;
  const $ = id => document.getElementById(id);
  const COLORS = ['#7c5cff', '#22b8cf', '#ff8fab', '#f7b731', '#20bf6b', '#fa8231', '#a55eea', '#4b7bec'];
  let roots = {};
  const f = {period: $('fPeriod'), semester: $('fSemester'), subject: $('fSubject')};
  let filtersReady = false;

  function draw(id, element) {
    const el = $(id);
    if (!roots[id]) roots[id] = ReactDOM.createRoot(el);
    roots[id].render(element);
  }
  function charts(d) {
    if (!window.Recharts || !window.React || !window.ReactDOM) {
      ['chartPie', 'chartBar'].forEach(i => $(i).innerHTML = '<p class="muted">Charts could not be loaded. Check your internet connection and refresh the page.</p>'); return;
    }
    const R = Recharts, h = React.createElement;
    const pie = d.subjects.filter(s => s.doubts > 0).map(s => ({name: s.name, doubts: s.doubts, percent: s.percent}));
    if (pie.length) draw('chartPie', h(R.ResponsiveContainer, {width: '100%', height: 300},
      h(R.PieChart, null,
        h(R.Pie, {data: pie, dataKey: 'doubts', nameKey: 'name', innerRadius: 55, outerRadius: 105, paddingAngle: 2, label: e => e.percent + '%'},
          pie.map((_, i) => h(R.Cell, {key: i, fill: COLORS[i % COLORS.length]}))),
        h(R.Tooltip, {formatter: (v, n, p) => [v + ' doubts (' + p.payload.percent + '%)', p.payload.name]}),
        h(R.Legend, null))));
    else $('chartPie').innerHTML = '<p class="muted">No doubts in this period.</p>';
    const bars = d.subjects.map(s => ({name: s.name.length > 16 ? s.name.slice(0, 15) + '…' : s.name, Doubts: s.doubts, 'Correct MCQ answers': s.correct, 'Incorrect MCQ answers': s.incorrect}));
    draw('chartBar', h(R.ResponsiveContainer, {width: '100%', height: 300},
      h(R.BarChart, {data: bars, margin: {top: 10, right: 10, left: -10, bottom: 0}},
        h(R.CartesianGrid, {strokeDasharray: '3 3', stroke: 'rgba(120,120,160,.25)'}),
        h(R.XAxis, {dataKey: 'name', fontSize: 12}), h(R.YAxis, {allowDecimals: false, fontSize: 12}),
        h(R.Tooltip, null), h(R.Legend, null),
        h(R.Bar, {dataKey: 'Doubts', fill: '#7c5cff', radius: [4, 4, 0, 0]}),
        h(R.Bar, {dataKey: 'Correct MCQ answers', fill: '#20bf6b', radius: [4, 4, 0, 0]}),
        h(R.Bar, {dataKey: 'Incorrect MCQ answers', fill: '#fa8231', radius: [4, 4, 0, 0]}))));
  }

  const topicList = (title, items, note) => `<div class="topic-col"><h3>${title}</h3>${items.length ? '<ul>' + items.map(t => `<li><b>${esc(t.topic)}</b> <small class="muted">${esc(t.subject)}</small><br><small>${note(t)}</small></li>`).join('') + '</ul>' : '<p class="muted small">Nothing to show yet.</p>'}</div>`;

  function render(d) {
    if (!filtersReady) {
      f.semester.innerHTML = '<option value="">All semesters</option>' + d.filters.semesters.map(s => `<option value="${s}">Semester ${s}</option>`).join('');
      f.subject.innerHTML = '<option value="">All subjects</option>' + d.filters.subjects.map(s => `<option value="${s.id}">${esc(s.name)} (Sem ${s.semester})</option>`).join('');
      filtersReady = true;
    }
    const st = $('anState'), bd = $('anBody');
    if (!d.has_data) {
      bd.hidden = true; st.hidden = false;
      st.innerHTML = `<div class="empty-state"><div class="empty-icon">📈</div><h3>${filtersReady && (f.period.value !== 'all' || f.semester.value || f.subject.value) ? 'No activity matches these filters' : 'Your analytics will appear here'}</h3><p class="muted">Ask a few doubts, answer concept checks and share understanding feedback. Insights are built only from your real activity, so nothing is shown until there is something to analyse.</p></div>`;
      return;
    }
    st.hidden = true; bd.hidden = false; charts(d);
    $('subjTable').innerHTML = '<tr><th>Subject</th><th>Doubts</th><th>Correct</th><th>Incorrect</th><th>Assessments completed</th><th>Understanding</th></tr>' + d.subjects.map(s =>
      `<tr><td>${esc(s.name)} <small class="muted">Sem ${s.semester}</small></td><td>${s.doubts}</td><td>${s.correct}</td><td>${s.incorrect}</td><td>${s.completed}</td><td>${s.understanding_pct === null ? '<span class="muted small">Not enough data yet</span>' : `<div class="meter"><span style="width:${s.understanding_pct}%"></span></div> <b>${s.understanding_pct}%</b> <small class="muted">(${s.signals} signal${s.signals === 1 ? '' : 's'})</small>`}</td></tr>`).join('');
    $('topicGrid').innerHTML =
      topicList('Frequently questioned', d.frequent_topics, t => `${t.doubts} doubts`) +
      topicList('Repeated clarification requests', d.repeated_clarification, t => `${t.clarifications} requests`) +
      topicList('Incorrect MCQ responses', d.incorrect_topics, t => `${t.incorrect} incorrect · ${t.correct} correct`) +
      topicList('Showing improvement', d.improving_topics, t => 'Recent results are stronger than earlier ones');
    const icon = {attention: '🎯', practice: '✏️', review: '🔁', positive: '🌟', info: '💡'};
    $('recs').innerHTML = d.recommendations.length ? '<ul class="recs">' + d.recommendations.map(r => `<li class="rec-${esc(r.kind)}">${icon[r.kind] || '💡'} ${esc(r.text)}</li>`).join('') + '</ul>'
      : '<p>No recommendations yet. As you complete assessments and share feedback, personalised suggestions will appear here. Asking many questions is a sign of curiosity and is never counted against you.</p>';
  }

  async function load() {
    const q = new URLSearchParams({period: f.period.value});
    if (f.semester.value) q.set('semester', f.semester.value);
    if (f.subject.value) q.set('subject_id', f.subject.value);
    const {ok, data} = await get('/api/analytics?' + q);
    if (!ok) { $('anState').hidden = false; $('anState').innerHTML = '<p class="muted">Your analytics could not be loaded. Please refresh the page.</p>'; return; }
    render(data);
  }
  Object.values(f).forEach(el => el.addEventListener('change', load));
  document.addEventListener('solvo:notifications', load);
  load();
})();
