'use strict';

const EXAMPLES = [
  'How do I secure an MCP server with Azure API Management?',
  'What is an agent identity in Microsoft Foundry?',
  'Show a Python sample that uploads a blob with DefaultAzureCredential',
];

const $ = id => document.getElementById(id);
const escapeHtml = s => s.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// Minimal, safe Markdown: everything is escaped first; only https links, code, bold, headings and lists are rendered.
function renderMarkdown(md) {
  const blocks = escapeHtml(md).split(/```/);
  return blocks.map((block, i) => {
    if (i % 2) return `<pre><code>${block.replace(/^[a-z]*\n/, '')}</code></pre>`;
    const inline = t => t
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    let html = '', list = null;
    for (const line of block.split('\n')) {
      const item = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/);
      if (item) {
        const tag = /^\s*\d+\./.test(line) ? 'ol' : 'ul';
        if (list !== tag) { if (list) html += `</${list}>`; html += `<${tag}>`; list = tag; }
        html += `<li>${inline(item[1])}</li>`;
        continue;
      }
      if (list) { html += `</${list}>`; list = null; }
      const h = line.match(/^(#{1,4})\s+(.*)/);
      if (h) html += `<h${h[1].length + 2}>${inline(h[2])}</h${h[1].length + 2}>`;
      else if (line.trim()) html += `<p>${inline(line)}</p>`;
    }
    return html + (list ? `</${list}>` : '');
  }).join('');
}

function setStatus(kind, html) {
  const el = $('status');
  el.className = `status ${kind}`;
  el.innerHTML = html;
  el.hidden = false;
}

function showTools(tools) {
  $('tools').innerHTML = tools.map(t => {
    const raw = t.arguments ? (typeof t.arguments === 'string' ? t.arguments : JSON.stringify(t.arguments)) : '';
    const args = raw ? ` <code>${escapeHtml(raw.slice(0, 300))}</code>` : '';
    const state = t.error ? `<span class="bad">✗ ${escapeHtml(String(t.error).slice(0, 300))}</span>` : '<span class="ok">✓</span>';
    return `<li>${state} <b>${escapeHtml(t.name)}</b>${args}</li>`;
  }).join('') || '<li>No MCP calls were made.</li>';
  $('activity').hidden = false;
}

async function ask(question) {
  $('send').disabled = true;
  $('answer').hidden = true;
  $('activity').hidden = true;
  setStatus('working', '<span class="spinner"></span>Agent is calling the Microsoft Learn MCP server through APIM…');
  const started = window.Flow ? Flow.start(question) : Promise.resolve();
  try {
    const response = await fetch('/api/ask', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question }),
    });
    const data = await response.json();
    await started;
    if (!response.ok) {
      setStatus('error', escapeHtml(data.error || `HTTP ${response.status}`));
      if (window.Flow) Flow.fail(data.error || `HTTP ${response.status}`);
      return;
    }
    setStatus(data.status, `${escapeHtml(data.message)} <span class="sub">(${data.seconds}s)</span>`);
    $('answer').innerHTML = renderMarkdown(data.answer);
    $('answer').hidden = false;
    showTools(data.tools || []);
    if (window.Flow) Flow.finish(data);
  } catch (error) {
    await started;
    setStatus('error', `Request failed: ${escapeHtml(String(error))}`);
    if (window.Flow) Flow.fail(String(error));
  } finally {
    $('send').disabled = false;
  }
}

async function init() {
  let cfg = {};
  try {
    cfg = await (await fetch('/api/config')).json();
    const rows = [
      ['Agent', cfg.agentName], ['Agent identity (JWT azp/oid)', cfg.agentIdentityAppId],
      ['MCP server (APIM)', cfg.mcpServerUrl], ['JWT audience', cfg.mcpAudience], ['Required app role', cfg.mcpAppRole],
    ];
    $('facts').innerHTML = rows.map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(String(v))}</dd>`).join('');
  } catch { /* facts are informational only */ }
  if (window.Flow) Flow.init(cfg);
  $('examples').innerHTML = EXAMPLES.map((q, i) => `<button type="button" data-i="${i}">${escapeHtml(q)}</button>`).join('');
  $('examples').addEventListener('click', e => {
    const b = e.target.closest('button');
    if (b) { $('question').value = EXAMPLES[Number(b.dataset.i)]; $('question').focus(); }
  });
  $('ask').addEventListener('submit', e => {
    e.preventDefault();
    const q = $('question').value.trim();
    if (q) ask(q);
  });
  $('question').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) $('ask').requestSubmit();
  });
}

init();
