import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const modelScript = html.match(/<script id="simulation-model">([\s\S]*?)<\/script>/)[1];
const model = vm.runInNewContext(`${modelScript}\nAFG;`);

test('all inline scripts are valid JavaScript without a build step', () => {
  for (const [, source] of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)) {
    assert.doesNotThrow(() => new vm.Script(source));
  }
});

test('the happy path reaches customer data only after both trust contracts', () => {
  const steps = model.getSteps('happy');
  const backendIndex = steps.findIndex(step => step.backendRequest);
  const beforeBackend = steps.slice(0, backendIndex);

  assert.ok(beforeBackend.some(step => step.node === 'mcp' && step.phase === 'policy' && step.checks.every(check => check.pass)));
  assert.ok(beforeBackend.some(step => step.node === 'rest' && step.phase === 'policy' && step.checks.every(check => check.pass)));
  assert.ok(beforeBackend.some(step => step.issue === 'backend'));
  assert.ok(beforeBackend.some(step => step.node === 'ingress' && step.checks.every(check => check.pass)));
  assert.equal(steps[backendIndex].token, 'backend');
  assert.equal(steps.at(-1).outcome, 'success');
  assert.equal(model.summarize(steps).backend, 1);
  assert.equal(model.summarize(steps).tokens, 3);
});

test('model inference uses its own token and does not masquerade as an APIM hop', () => {
  const modelCall = model.getSteps('happy').find(step => step.node === 'foundry');
  assert.equal(modelCall.from, 'agent');
  assert.equal(modelCall.token, 'model');
  assert.notEqual(model.tokens.model.audience, model.tokens.client.audience);
  assert.notEqual(model.tokens.backend.azp, model.tokens.client.azp);
});

test('blocked scenarios terminate at their enforcing boundary with no success response', () => {
  const boundaries = {
    notoken: ['mcp', '401'],
    wrongaud: ['mcp', '401'],
    unassigned: ['entra', 'AADSTS501051'],
    ratelimit: ['mcp', '429'],
    bypass: ['ingress', '403'],
    passthrough: ['api', '401'],
    norole: ['rest', '500'],
  };
  for (const [key, [node, code]] of Object.entries(boundaries)) {
    const steps = model.getSteps(key);
    const terminal = steps.at(-1);
    assert.equal(terminal.node, node, key);
    assert.equal(terminal.code, code, key);
    assert.equal(terminal.blocked, true, key);
    assert.equal(steps.filter(step => step.terminal).length, 1, key);
    assert.equal(steps.some(step => step.outcome === 'success'), false, key);
    assert.equal(model.summarize(steps).backend, key === 'passthrough' ? 1 : 0, key);
  }
});

test('token passthrough passes network admission but fails backend identity validation', () => {
  const steps = model.getSteps('passthrough');
  const ingress = steps.find(step => step.node === 'ingress');
  assert.ok(ingress.checks.every(check => check.pass));
  assert.equal(steps.at(-1).token, 'client');
  assert.ok(steps.at(-1).checks.some(check => !check.pass && check.label.includes('aud')));
  assert.equal(steps.some(step => step.issue === 'backend'), false);
});

test('missing role grants fail token issuance rather than fabricating a role-less token', () => {
  assert.equal(model.summarize(model.getSteps('unassigned')).tokens, 0);
  const backendRoleFailure = model.getSteps('norole');
  assert.equal(model.summarize(backendRoleFailure).tokens, 1);
  assert.equal(backendRoleFailure.some(step => step.issue === 'backend'), false);
});

test('replaying or switching scenarios cannot retain issued tokens or visited checks', () => {
  const happy = model.getSteps('happy');
  happy[1].checks[0].pass = false;
  assert.equal(model.getSteps('happy')[1].checks[0].pass, true);
  assert.equal(model.summarize(model.getSteps('bypass')).tokens, 0);
  assert.equal(model.summarize([]).checks, 0);
});

test('rate limiting rejects an authenticated request, not the credential itself', () => {
  const terminal = model.getSteps('ratelimit').at(-1);
  assert.ok(terminal.checks.slice(0, -1).every(check => check.pass));
  assert.equal(terminal.checks.at(-1).pass, false);
  assert.equal(terminal.token, 'client');
});
