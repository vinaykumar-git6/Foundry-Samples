import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, mkdtempSync, writeFileSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { Script } from 'node:vm';
import { buildHtml, validateModel } from './render.mjs';

const example = JSON.parse(readFileSync(new URL('../examples/order-platform.json', import.meta.url), 'utf8'));
const fresh = () => structuredClone(example);
const renderer = fileURLToPath(new URL('./render.mjs', import.meta.url));

test('models parallel delivery, bounded retry and a rejection with no downstream hops', () => {
  const model = validateModel(fresh());
  const happy = model.scenarios.find(item => item.id === 'accepted');
  assert.ok(happy.steps.some(step => step.edges?.length === 2));
  const rejected = model.scenarios.find(item => item.id === 'rejected');
  assert.deepEqual(rejected.steps.flatMap(step => step.edges ?? []), ['submit', 'reject']);
  assert.equal(rejected.steps.at(-1).status, 'blocked');
  const retry = model.scenarios.find(item => item.id === 'retry');
  assert.equal(retry.steps.filter(step => step.edges?.includes('notify')).length, 2);
  assert.equal(retry.steps.filter(step => step.edges?.includes('reserve')).length, 1);
});

test('supports local-only actions, identity/control edges, loops and disconnected overview nodes', () => {
  const model = fresh();
  model.nodes[0].kind = 'identity';
  model.edges[0].kind = 'identity';
  model.edges[0].from = model.edges[0].to;
  model.scenarios = [{
    ...model.scenarios[0],
    steps: [{ title: 'Local policy decision', detail: 'No network hop.', focus: ['gateway'], status: 'success', durationMs: 100 }],
  }];
  assert.equal(validateModel(model), model);
  assert.ok(buildHtml(model).includes('"focus":["gateway"]'));
});

test('rejects broken references, duplicate identities and overlapping layout cells', () => {
  for (const [mutate, expected] of [
    [model => { model.edges[0].to = 'missing'; }, /unknown edge endpoint/],
    [model => { model.nodes[0].group = 'missing'; }, /unknown group/],
    [model => { model.nodes[1].id = model.nodes[0].id; }, /duplicate ID/],
    [model => { model.nodes[1].column = model.nodes[0].column; }, /overlapping/],
    [model => { model.scenarios[0].steps[0].edges = ['missing']; }, /unknown reference/],
    [model => { model.nodes[0].column = -1; }, /integer from 0 to 19/],
    [model => { model.scenarios[0].steps[0].edges = ['submit', 'submit']; }, /duplicate reference/],
  ]) {
    const model = fresh(); mutate(model);
    assert.throws(() => validateModel(model), expected);
  }
});

test('requires honest evidence and explanations for assumptions', () => {
  const observed = fresh();
  observed.nodes[0].basis = 'observed'; observed.nodes[0].evidence = [];
  assert.throws(() => validateModel(observed), /observed claims require a source/);
  const unexplained = fresh(); delete unexplained.edges[0].notes;
  assert.throws(() => validateModel(unexplained), /notes: expected a nonempty string/);
  const unknown = fresh(); unknown.scenarios[0].evidence = ['not-a-source'];
  assert.throws(() => validateModel(unknown), /unknown reference/);
});

test('rejects empty frames, invalid timing/checks and success after a terminal outcome', () => {
  for (const [mutate, expected] of [
    [model => { delete model.scenarios[0].steps[0].edges; }, /requires at least one/],
    [model => { model.scenarios[0].steps[0].durationMs = 0; }, /100 to 60000/],
    [model => { model.scenarios[0].steps[0].status = 'failure'; }, /no frames may follow/],
    [model => { model.scenarios[0].steps.at(-1).status = 'running'; }, /last frame must be/],
    [model => { model.scenarios[0].steps[1].checks[0].pass = 'false'; }, /expected a boolean/],
    [model => { model.scenarios[0].steps.at(-1).checks[0].pass = false; }, /failed checks require/],
  ]) {
    const model = fresh(); mutate(model);
    assert.throws(() => validateModel(model), expected);
  }
});

test('safely embeds hostile diagram labels and payloads without changing their text', () => {
  const model = fresh();
  model.title = '</script><img src=x onerror=alert(1)> & $& \u2028 \u2029';
  model.scenarios[0].steps[0].payload = { text: '</script><script>throw new Error("injected")</script>' };
  const html = buildHtml(model);
  assert.ok(!html.includes('<img src=x'));
  const embedded = html.match(/<script type="application\/json" id="architecture-model">([\s\S]*?)<\/script>/)[1];
  assert.deepEqual(JSON.parse(embedded), model);
  assert.ok(!embedded.includes('<'));
  assert.ok(!html.includes('<!-- ARCH_SIMULATION_MODEL -->'));
  for (const [, attributes, script] of html.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)) {
    if (!attributes.includes('application/json')) assert.doesNotThrow(() => new Script(script));
  }
  assert.doesNotMatch(html, /<(?:script|link|img)[^>]+(?:src|href)=["']https?:/i);
});

test('CLI validates without writing and refuses overwrites until explicitly requested', t => {
  const directory = mkdtempSync(join(tmpdir(), 'arch-simulation-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const input = join(directory, 'model.json'), output = join(directory, 'page.html');
  writeFileSync(input, JSON.stringify(example));
  const run = (...args) => spawnSync(process.execPath, [renderer, '--model', input, ...args], { encoding: 'utf8' });
  assert.equal(run('--check').status, 0);
  assert.equal(existsSync(output), false);
  assert.equal(run('--out', output).status, 0);
  writeFileSync(output, 'keep this existing page');
  assert.notEqual(run('--out', output).status, 0);
  assert.equal(readFileSync(output, 'utf8'), 'keep this existing page');
  assert.equal(run('--out', output, '--force').status, 0);
  assert.ok(readFileSync(output, 'utf8').startsWith('<!doctype html>'));
  assert.deepEqual(JSON.parse(readFileSync(input, 'utf8')), example);
  assert.notEqual(run('--out', input, '--force').status, 0);
  assert.notEqual(run('--out', output, '--unknown').status, 0);
});
