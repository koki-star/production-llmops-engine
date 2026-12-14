# Simple web page for the demo: chat box, cache badges, counters and a trace waterfall.
PAGE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>LLMOps Live Operations Cockpit</title>
<style>
  body { font-family: Arial, sans-serif; margin: 24px; background: #f5f6f8; color: #222; }
  h1 { margin: 0 0 4px 0; font-size: 24px; }
  .model { color: #555; margin-bottom: 16px; }
  .box { background: white; border-radius: 8px; padding: 16px; margin-bottom: 16px; box-shadow: 0 1px 3px #ccc; }
  textarea { width: 100%; height: 50px; font-size: 16px; }
  button { font-size: 14px; padding: 6px 12px; margin: 4px 4px 0 0; cursor: pointer; }
  .counters { display: flex; gap: 16px; }
  .counter { flex: 1; text-align: center; }
  .counter b { display: block; font-size: 22px; }
  .badge { display: inline-block; padding: 6px 10px; border-radius: 6px; font-weight: bold; color: white; }
  .HIT { background: #1a8f3c; } .MISS { background: #c26a00; } .BYPASS { background: #6b4bc8; } .ERROR { background: #b00020; }
  .bar-row { display: flex; align-items: center; font-size: 13px; margin: 3px 0; }
  .bar-label { width: 230px; }
  .bar-track { flex: 1; background: #eee; height: 16px; position: relative; }
  .bar { position: absolute; height: 16px; background: #3b7ddd; }
  .bar.err { background: #b00020; }
  .bar-ms { width: 90px; text-align: right; }
</style>
</head>
<body>
<h1>LLMOps Live Operations Cockpit</h1>
<div class="model">Model: <b>__MODEL_LABEL__</b> | Cache: Redis vector search, similarity &gt;= 0.95 | Demo data is made up</div>

<div class="box">
  <textarea id="msg">How do I request access to the staging Kubernetes cluster?</textarea><br>
  <label><input type="checkbox" id="force"> Force Cache Bypass</label>
  <button onclick="send()">Send</button>
  <button onclick="clearCache()">Clear cache</button><br>
  Examples:
  <button onclick="ex('How do I request access to the staging Kubernetes cluster?')">1 New question</button>
  <button onclick="ex('How do I get access to the staging Kubernetes cluster?')">2 Paraphrase</button>
  <button onclick="ex('My employee id is 48213, how do I reset my password?')">3 Personal data</button>
  <button onclick="ex('What time is it right now on the server?')">4 Time-sensitive</button>
</div>

<div class="box counters">
  <div class="counter">Total Queries Processed<b id="c_total">0</b></div>
  <div class="counter">Cache Hit Rate<b id="c_rate">0%</b></div>
  <div class="counter">Cumulative Latency Saved<b id="c_lat">0.00 s</b></div>
  <div class="counter">Estimated Dollars Saved<b id="c_usd">$0.0000</b></div>
</div>

<div id="results"></div>

<script>
function ex(t) { document.getElementById('msg').value = t; }

async function loadStats() {
  const s = await (await fetch('/metrics')).json();
  document.getElementById('c_total').textContent = s.total;
  document.getElementById('c_rate').textContent = Math.round(s.hit_rate * 100) + '%';
  document.getElementById('c_lat').textContent = (s.latency_saved_ms / 1000).toFixed(2) + ' s';
  document.getElementById('c_usd').textContent = '$' + s.dollars_saved.toFixed(4);
}

function badge(r) {
  const ms = Math.round(r.latency_ms) + ' ms';
  if (r.cache_status === 'HIT') return '<span class="badge HIT">&#9889; CACHE HIT (Redis vector store) - ' + ms + ' - $0.0000</span> similarity ' + r.similarity;
  const cost = ' - est. $' + r.cost_usd.toFixed(4);
  if (r.cache_status === 'MISS') return '<span class="badge MISS">&#129302; CACHE MISS (model call) - ' + ms + cost + '</span>' + (r.similarity !== null ? ' best similarity ' + r.similarity : '');
  return '<span class="badge BYPASS">&#128683; CACHE BYPASS (' + r.bypass_reason + ') - ' + ms + cost + '</span>';
}

function waterfall(r) {
  const total = r.spans.length ? r.spans[0].duration_ms : 1;
  let html = '';
  for (const s of r.spans) {
    const left = (s.offset_ms / total) * 100;
    const width = Math.max((s.duration_ms / total) * 100, 0.5);
    html += '<div class="bar-row"><div class="bar-label">' + '&nbsp;&nbsp;&nbsp;'.repeat(s.depth) + s.name + '</div>' +
      '<div class="bar-track"><div class="bar' + (s.status === 'ERROR' ? ' err' : '') + '" style="left:' + left + '%;width:' + width + '%"></div></div>' +
      '<div class="bar-ms">' + s.duration_ms.toFixed(1) + ' ms</div></div>';
  }
  return html;
}

async function send() {
  const message = document.getElementById('msg').value;
  const force = document.getElementById('force').checked;
  const div = document.createElement('div');
  div.className = 'box';
  div.textContent = 'Sending: ' + message;
  document.getElementById('results').prepend(div);
  const res = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message: message, session_id: 'demo-session', force_refresh: force }) });
  const r = await res.json();
  if (!res.ok) {
    div.innerHTML = '<span class="badge ERROR">ERROR ' + res.status + '</span> ';
    div.appendChild(document.createTextNode(typeof r.detail === 'string' ? r.detail : 'The message is not valid (1 to 500 characters).'));
    return;
  }
  div.innerHTML = '<div><b>Q:</b> ' + message.replace(/</g, '&lt;') + '</div><p>' + badge(r) + '</p>' +
    '<div><b>Answer:</b> ' + r.answer.replace(/</g, '&lt;') + '</div>' +
    '<p>Model called: <b>' + (r.llm_called ? 'yes' : 'no, skipped') + '</b> | tokens ' + r.prompt_tokens + ' prompt + ' + r.completion_tokens + ' completion' +
    ' | <a href="' + r.trace_url + '" target="_blank">Open trace in Phoenix</a></p>' +
    '<div><b>Trace waterfall</b> (trace ' + r.trace_id.slice(0, 8) + ')</div>' + waterfall(r);
  loadStats();
}

async function clearCache() {
  await fetch('/api/cache/clear', { method: 'POST' });
  document.getElementById('results').innerHTML = '';
  loadStats();
}

loadStats();
</script>
</body>
</html>
"""
