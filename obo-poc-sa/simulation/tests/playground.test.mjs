import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const html = readFileSync(new URL('../playground.html', import.meta.url), 'utf8');
const modelScript = html.match(/<script id="simulation-model">([\s\S]*?)<\/script>/)[1];
const model = vm.runInNewContext(`${modelScript}\nOBO;`);

test('all inline scripts compile without a build or external runtime', () => {
  for (const [, script] of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)) {
    assert.doesNotThrow(() => new vm.Script(script));
  }
  assert.doesNotMatch(html, /<script[^>]+src=|<link[^>]+(?:stylesheet|preload)/i);
});

test('operations reach only their own planes with audience-specific user tokens', () => {
  const expected = { containers: ['T4'], accounts: ['T3'], inspect: ['T3', 'T4'] };
  for (const [operation, tokens] of Object.entries(expected)) {
    const steps = model.getSteps('happy', operation);
    const reads = steps.filter(step => step.azureRead);
    assert.deepEqual(Array.from(reads, step => step.token), tokens);
    assert.equal(model.summarize(steps).tokens, tokens.length + 2);
    assert.equal(model.summarize(steps).reads, tokens.length);
    assert.equal(steps.some(step => step.id === 'private-endpoint'), operation !== 'accounts');
    assert.equal(steps.at(-1).outcome, 'success');
    for (const read of reads) {
      const prior = steps.slice(0, steps.indexOf(read));
      assert.ok(prior.some(step => step.issue === read.token));
      assert.ok(prior.some(step => step.id === 'gateway' && step.checks.every(check => check.pass)));
      assert.ok(prior.some(step => step.id === 'ingress' && step.checks.every(check => check.pass)));
      if (read.token === 'T4') assert.ok(prior.some(step => step.id === 'private-endpoint'));
    }
  }
});

test('APIM preserves T2 and both OBO exchanges preserve the user, not the app principal', () => {
  const steps = model.getSteps('happy', 'inspect');
  const gateway = steps.find(step => step.id === 'gateway');
  const ingress = steps.find(step => step.id === 'ingress');
  assert.equal(ingress.token, gateway.token);
  assert.equal(ingress.forwarded, true);
  assert.equal(ingress.payload.tokenReplacement, false);
  assert.equal(steps.filter(step => step.issue === 'T2').length, 1);
  for (const key of ['T1', 'T2', 'T3', 'T4']) assert.equal(model.tokens[key].oid, model.tokens.T1.oid);
  assert.notEqual(model.tokens.T1.caller, model.tokens.T2.caller);
  assert.notEqual(model.tokens.T2.caller, model.tokens.T4.caller);
  assert.equal(steps.find(step => step.id === 'exchange-T4').token, 'T2');
});

test('each fault stops at its enforcing boundary without fabricated success or results', () => {
  const expected = {
    'consent-b': ['entra', 'CONSENT', 1, 0],
    'consent-c': ['entra', 'CONSENT', 2, 0],
    wrongaud: ['apim', '401', 2, 0],
    wrongcaller: ['apim', '401', 2, 0],
    apponly: ['apim', '401', 2, 0],
    ratelimit: ['apim', '429', 2, 0],
    bypass: ['mcp', '403', 0, 0],
    network: ['pe', 'NETWORK', 3, 0],
    rbac: ['storage', '403', 3, 1],
  };
  for (const [scenario, [boundary, code, tokens, reads]] of Object.entries(expected)) {
    const steps = model.getSteps(scenario);
    const last = steps.at(-1);
    assert.equal(last.to, boundary, scenario);
    assert.equal(last.code, code, scenario);
    assert.equal(last.blocked, true, scenario);
    assert.equal(last.checks.at(-1).pass, false, scenario);
    assert.equal(steps.filter(step => step.terminal).length, 1, scenario);
    assert.equal(steps.some(step => step.outcome === 'success' || step.data), false, scenario);
    assert.equal(model.summarize(steps).tokens, tokens, scenario);
    assert.equal(model.summarize(steps).reads, reads, scenario);
  }
});

test('downstream consent and RBAC failures follow the selected resource, not always Blob', () => {
  for (const operation of ['accounts', 'inspect']) {
    const consent = model.getSteps('consent-c', operation);
    assert.equal(consent.at(-1).id, 'exchange-T3');
    assert.equal(consent.some(step => step.issue === 'T3' || step.issue === 'T4'), false);
    const denied = model.getSteps('rbac', operation);
    assert.equal(denied.at(-1).to, 'arm');
    assert.equal(denied.at(-1).token, 'T3');
    assert.equal(denied.some(step => step.issue === 'T4'), false);
  }
  assert.throws(() => model.getSteps('network', 'accounts'), /requires a Blob operation/);
});

test('quota denial follows authentication; token and caller faults stop before rate limiting', () => {
  const limited = model.getSteps('ratelimit').at(-1);
  assert.equal(limited.checks.length, 5);
  assert.ok(limited.checks.slice(0, -1).every(check => check.pass));
  assert.equal(limited.token, 'T2');
  const app = model.getSteps('apponly').at(-1);
  assert.equal(app.token, 'app');
  assert.equal(model.tokens.app.scope, undefined);
  assert.notEqual(model.tokens.app.oid, model.tokens.T1.oid);
  assert.equal(app.checks.at(-1).label, 'scp includes Mcp.Tools.ReadWrite');
  assert.equal(model.getSteps('wrongcaller').at(-1).checks.at(-1).label, 'azp/appid = configured agent identity');
});

test('every compatible scenario has complete, independently resettable routes', () => {
  const nodes = new Set(model.nodes.map(node => node.id));
  for (const operation of Object.keys(model.operations)) {
    for (const scenario of model.scenarios) {
      if (scenario.blobOnly && !model.operations[operation].blob) continue;
      const steps = model.getSteps(scenario.id, operation);
      assert.equal(new Set(steps.map(step => step.id)).size, steps.length);
      for (const step of steps) {
        assert.ok(nodes.has(step.from) && nodes.has(step.to), step.id);
        if (step.token) assert.ok(model.tokens[step.token], step.id);
      }
      steps[0].checks[0].pass = false;
      assert.equal(model.getSteps('happy', operation)[0].checks[0].pass, true);
    }
  }
  assert.deepEqual({ ...model.summarize([]) }, { tokens: 0, reads: 0, checks: 0 });
  assert.throws(() => model.getSteps('typo'), /Unknown simulation/);
  assert.throws(() => model.getSteps('happy', 'delete'), /Unknown simulation/);
});
