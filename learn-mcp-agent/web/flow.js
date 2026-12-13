'use strict';
// Live flow panel: shows what happens when you click Ask.
// While the request runs it animates the hops the page itself makes; when Foundry answers it replays the agent's
// part from the ACTUAL mcp_call items in the response. Token claims shown are the configured ones — the page never
// sees the agent's JWT (Agent Service adds it).

window.Flow = (() => {
  const NODES = [
    ['user', 'You', 'browser'], ['app', 'app.py', 'localhost:8770'],     ['agent', 'Foundry agent', 'prompt agent'],
        ['entra', 'Entra ID', 'token issuer'], ['apim', 'API Management', 'JWT-protected MCP API'], ['learn', 'Microsoft Learn MCP', 'public'],
  ];
  const TOKEN_STYLE = { YOU: '#58a6ff', JWT: '#f778ba', none: '#8b949e', bad: '#f85149' };
  let cfg = {}, run = 0, waitTimer = null, lastData = null;
  const $ = id => document.getElementById(id);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const sleep = ms => new Promise(r => setTimeout(r, reduce ? 0 : ms));

  const TOKENS = () => ({
    YOU: { title: 'Your token → Foundry agent', rows: [['aud', 'https://ai.azure.com'], ['oid', 'you (az login)'],
      ['used for', 'calling the agent only — never sent to MCP']] },
    JWT: { title: 'Agent JWT → APIM', rows: [['aud', cfg.mcpAudience || 'Learn MCP API'], ['roles', cfg.mcpAppRole || 'Tools.Read.All'],
      ['idtyp', 'app — no user'], ['azp / oid', `${cfg.agentIdentityAppId || ''} (agent identity)`], ['added by', 'Agent Service (not visible to this page)']] },
    none: { title: 'No token', rows: [['why', 'APIM deleted the Authorization header — Learn MCP is a public backend']] },
  });

  function build() {
    $('flow-nodes').innerHTML = NODES.map(([id, name, sub]) =>
      `<div class="fnode" id="fn-${id}"><div class="fdot"></div><div class="fname">${name}</div><div class="fsub">${sub}</div></div>`).join('');
    reset();
  }

  function reset() {
    run++;
    clearInterval(waitTimer);
    $('flow-log').innerHTML = '';
    $('flow-token').innerHTML = '';
    $('flow-caption').textContent = 'Click Ask to watch the request travel.';
    $('flow-packet').hidden = true;
    document.querySelectorAll('.fnode').forEach(n => n.classList.remove('active', 'busy', 'bad', 'ok'));
    $('flow-replay').hidden = true;
  }

  function center(id) {
    const stage = $('flow-stage').getBoundingClientRect();
    const r = $(`fn-${id}`).querySelector('.fdot').getBoundingClientRect();
    return { x: r.left + r.width / 2 - stage.left, y: r.top + r.height / 2 - stage.top };
  }

  function showToken(kind) {
    const t = TOKENS()[kind];
    $('flow-token').innerHTML = t ? `<div class="ftok tok-${kind.toLowerCase()}"><b>${esc(t.title)}</b>` +
      t.rows.map(([k, v]) => `<div><span>${esc(k)}</span>${esc(v)}</div>`).join('') + '</div>' : '';
  }

  function log(text, kind = 'ok') {
    const li = document.createElement('li');
    li.className = kind;
    li.innerHTML = text;
    $('flow-log').appendChild(li);
    li.scrollIntoView({ block: 'nearest' });
  }

  function mark(ids, cls) {
    document.querySelectorAll('.fnode').forEach(n => n.classList.remove('active'));
    for (const id of ids) $(`fn-${id}`).classList.add(cls);
  }

  async function hop(gen, from, to, caption, token = 'none', kind = 'ok') {
    if (gen !== run) return false;
    mark([from, to], 'active');
    $('flow-caption').innerHTML = caption;
    showToken(token);
    const p = $('flow-packet'), a = center(from), b = center(to);
    p.textContent = token === 'none' ? '{ }' : token;
    p.style.background = kind === 'bad' ? TOKEN_STYLE.bad : TOKEN_STYLE[token];
    p.style.transition = 'none';
    p.style.transform = `translate(${a.x}px, ${a.y}px)`;
    p.hidden = false;
    await sleep(30);
    p.style.transition = `transform ${reduce ? 0 : 700}ms ease-in-out`;
    p.style.transform = `translate(${b.x}px, ${b.y}px)`;
    await sleep(800);
    if (gen !== run) return false;
    log(caption, kind);
    return true;
  }

  async function act(gen, at, caption, kind = 'ok', token) {
    if (gen !== run) return false;
    mark([at], 'active');
    $(`fn-${at}`).classList.toggle('bad', kind === 'bad');
    $('flow-caption').innerHTML = caption;
    if (token) showToken(token);
    await sleep(900);
    if (gen !== run) return false;
    log(caption, kind);
    return true;
  }

  async function start(question) {
    reset();
    const gen = run;
    await hop(gen, 'user', 'app', `You → app.py: <code>POST /api/ask</code> "${esc(question.slice(0, 60))}${question.length > 60 ? '…' : ''}"`);
    await hop(gen, 'app', 'agent', 'app.py → Foundry agent: Responses API with <b>your</b> token (Foundry RBAC)', 'YOU');
    if (gen !== run) return;
    $('flow-packet').hidden = true;
    mark([], 'active');
    ['agent', 'apim', 'learn'].forEach(id => $(`fn-${id}`).classList.add('busy'));
    let s = 0;
    $('flow-caption').innerHTML = 'Agent is working: model ⇄ Learn tools through APIM… <span id="flow-secs">0s</span>';
    waitTimer = setInterval(() => { const el = $('flow-secs'); if (el) el.textContent = `${++s}s`; }, 1000);
  }

  function stopWaiting() {
    clearInterval(waitTimer);
    document.querySelectorAll('.fnode').forEach(n => n.classList.remove('busy'));
  }

  async function replayAgent(gen, data) {
    const calls = (data.tools || []);
    let first = true;
    for (const t of calls) {
      const name = t.type === 'mcp_list_tools' ? 'tools/list' : `tools/call <b>${esc(t.name)}</b>`;
      if (first) {
        if (!await act(gen, 'agent', 'Model decides to use a Microsoft Learn tool')) return;
        if (!await hop(gen, 'agent', 'entra', 'Agent identity asks Entra for a token (blueprint credential, no secret)', 'none')) return;
        if (!await hop(gen, 'entra', 'agent', `Entra issues the agent's <b>JWT</b> (aud = Learn MCP API, roles = ${esc(cfg.mcpAppRole || 'Tools.Read.All')})`, 'JWT')) return;
        first = false;
      }
      let args = '';
      if (t.arguments) {
        try { const a = typeof t.arguments === 'string' ? JSON.parse(t.arguments) : t.arguments; args = Object.values(a)[0]; } catch { /* ignore */ }
      }
      const argText = args ? ` <span class="farg">${esc(String(args).slice(0, 70))}</span>` : '';
      if (!await hop(gen, 'agent', 'apim', `Agent → APIM: ${name}${argText} + <code>Authorization: Bearer JWT</code>`, 'JWT')) return;
      if (t.error) {
        await act(gen, 'apim', `APIM rejected the call: ${esc(String(t.error).slice(0, 120))}`, 'bad', 'JWT');
        return;
      }
      if (!await act(gen, 'apim', 'APIM validates the JWT: tenant ✓ audience ✓ role ✓ — then deletes the Authorization header', 'ok', 'JWT')) return;
      if (!await hop(gen, 'apim', 'learn', `APIM → Learn MCP: ${name} (no token)`, 'none')) return;
      if (!await hop(gen, 'learn', 'agent', 'Learn → APIM → agent: results (streamed)', 'none')) return;
    }
    return true;
  }

  async function finish(data) {
    stopWaiting();
    const gen = run;
    if (!await replayAgent(gen, data)) return;
    if (!(data.tools || []).length && !await act(gen, 'agent', 'Agent answered without calling MCP', 'warn')) return;
    if (!await hop(gen, 'agent', 'app', 'Foundry → app.py: answer + the MCP calls it made', 'none')) return;
    if (!await hop(gen, 'app', 'user', `Answer shown (${data.seconds}s, ${(data.tools || []).filter(t => t.type === 'mcp_call').length} MCP call(s))`, 'none',
      data.status === 'success' ? 'ok' : 'warn')) return;
    $('flow-packet').hidden = true;
    mark([], 'active');
    $(`fn-${data.status === 'success' ? 'learn' : 'agent'}`).classList.add(data.status === 'success' ? 'ok' : 'bad');
    $('flow-caption').innerHTML = data.status === 'success'
      ? '✓ Done — replayed from the actual MCP calls Foundry returned.' : `⚠ ${esc(data.message)}`;
    $('flow-replay').hidden = false;
    lastData = data;
  }

  async function fail(message) {
    stopWaiting();
    const gen = run;
    const toolError = /tool_user_error/.test(message);
    if (toolError) {
      if (!await act(gen, 'agent', 'Model decides to use a Microsoft Learn tool')) return;
      if (!await hop(gen, 'agent', 'entra', 'Agent identity asks Entra for a token', 'none')) return;
      if (!await hop(gen, 'entra', 'agent', 'Entra issues the agent\'s JWT', 'JWT')) return;
      if (!await hop(gen, 'agent', 'apim', 'Agent → APIM: tools/call + Bearer JWT', 'JWT')) return;
      if (!await act(gen, 'apim', 'APIM rejected the JWT (403 = no app role, 401 = wrong audience) — Learn was never called', 'bad', 'JWT')) return;
      if (!await hop(gen, 'agent', 'app', 'Foundry → app.py: 400 tool_user_error', 'none', 'bad')) return;
    }
    if (!await hop(gen, 'app', 'user', 'Error shown on the page', 'none', 'bad')) return;
    $('flow-packet').hidden = true;
    $('flow-caption').innerHTML = toolError ? '✗ Stopped at API Management.' : `✗ ${esc(message.slice(0, 160))}`;
  }

  async function replay() {
    if (!lastData) return;
    const data = lastData;
    reset();
    const gen = run;
    await hop(gen, 'user', 'app', 'You → app.py: POST /api/ask');
    await hop(gen, 'app', 'agent', 'app.py → Foundry agent with <b>your</b> token', 'YOU');
    if (gen === run) await finish(data);
  }

  function init(config) {
    cfg = config || {};
    build();
    $('flow-replay').addEventListener('click', replay);
    window.addEventListener('resize', () => { $('flow-packet').hidden = true; });
  }

  return { init, start, finish, fail, reset };
})();
