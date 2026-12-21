#!/usr/bin/env node
// Original renderer for the arch-simulation skill; provenance: ../NOTICE.md.
import { readFileSync, mkdirSync, writeFileSync, realpathSync, existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASIS = ['observed', 'inferred', 'illustrative'];
const NODE_KINDS = ['user', 'service', 'gateway', 'identity', 'store', 'queue', 'compute', 'external', 'observe', 'edge'];
const EDGE_KINDS = ['request', 'event', 'data', 'identity', 'control'];
const STATUSES = ['running', 'warning', 'success', 'failure', 'blocked'];
const TERMINAL = ['success', 'failure', 'blocked'];

export function validateModel(model) {
  const fail = (path, message) => { throw new Error(`${path}: ${message}`); };
  const object = (value, path) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) fail(path, 'expected an object');
  };
  const text = (value, path) => {
    if (typeof value !== 'string' || !value.trim()) fail(path, 'expected a nonempty string');
  };
  const array = (value, path, min = 0, max = 1000) => {
    if (!Array.isArray(value) || value.length < min || value.length > max) fail(path, `expected an array with ${min}-${max} items`);
    return value;
  };
  const choice = (value, choices, path) => {
    if (!choices.includes(value)) fail(path, `expected one of ${choices.join(', ')}`);
  };
  const collection = (key, min, max) => {
    const ids = new Set();
    array(model[key], key, min, max).forEach((item, index) => {
      const path = `${key}[${index}]`;
      object(item, path);
      if (typeof item.id !== 'string' || !/^[a-z][a-z0-9-]{0,63}$/.test(item.id)) fail(`${path}.id`, 'expected a lowercase slug (max 64 characters)');
      if (ids.has(item.id)) fail(`${path}.id`, `duplicate ID ${item.id}`);
      ids.add(item.id);
      text(item.label, `${path}.label`);
    });
    return ids;
  };
  const references = (items, ids, path) => {
    array(items, path);
    const seen = new Set();
    items.forEach((id, index) => {
      if (!ids.has(id)) fail(`${path}[${index}]`, `unknown reference ${String(id)}`);
      if (seen.has(id)) fail(`${path}[${index}]`, `duplicate reference ${id}`);
      seen.add(id);
    });
  };
  object(model, 'model');
  if (model.version !== 1) fail('version', 'expected 1');
  text(model.title, 'title');
  text(model.description, 'description');
  for (const key of ['assumptions', 'limitations']) {
    array(model[key], key).forEach((item, index) => text(item, `${key}[${index}]`));
  }
  const sources = collection('sources', 1, 200);
  model.sources.forEach((source, index) => text(source.location, `sources[${index}].location`));
  const provenance = (item, path) => {
    choice(item.basis, BASIS, `${path}.basis`);
    references(item.evidence, sources, `${path}.evidence`);
    if (item.basis === 'observed' && item.evidence.length === 0) fail(`${path}.evidence`, 'observed claims require a source');
    if (item.basis !== 'observed' || item.notes !== undefined) text(item.notes, `${path}.notes`);
  };
  const groups = collection('groups', 1, 40);
  const nodes = collection('nodes', 1, 200);
  const cells = new Set();
  model.nodes.forEach((node, index) => {
    const path = `nodes[${index}]`;
    choice(node.kind, NODE_KINDS, `${path}.kind`);
    if (!groups.has(node.group)) fail(`${path}.group`, 'unknown group');
    if (!Number.isInteger(node.column) || node.column < 0 || node.column > 19) fail(`${path}.column`, 'expected an integer from 0 to 19');
    const cell = `${node.group}:${node.column}`;
    if (cells.has(cell)) fail(path, 'overlapping group/column cell');
    cells.add(cell);
    text(node.detail, `${path}.detail`);
    provenance(node, path);
  });
  const edges = collection('edges', 0, 500);
  model.edges.forEach((edge, index) => {
    const path = `edges[${index}]`;
    if (!nodes.has(edge.from) || !nodes.has(edge.to)) fail(path, 'unknown edge endpoint');
    choice(edge.kind, EDGE_KINDS, `${path}.kind`);
    text(edge.detail, `${path}.detail`);
    provenance(edge, path);
  });
  collection('scenarios', 1, 40);
  model.scenarios.forEach((scenario, index) => {
    const path = `scenarios[${index}]`;
    for (const key of ['description', 'expectation']) text(scenario[key], `${path}.${key}`);
    provenance(scenario, path);
    array(scenario.steps, `${path}.steps`, 1, 200).forEach((step, at) => {
      const stepPath = `${path}.steps[${at}]`;
      object(step, stepPath);
      text(step.title, `${stepPath}.title`);
      text(step.detail, `${stepPath}.detail`);
      choice(step.status, STATUSES, `${stepPath}.status`);
      if (!Number.isInteger(step.durationMs) || step.durationMs < 100 || step.durationMs > 60000) fail(`${stepPath}.durationMs`, 'expected an integer from 100 to 60000');
      references(step.edges ?? [], edges, `${stepPath}.edges`);
      references(step.focus ?? [], nodes, `${stepPath}.focus`);
      if (!(step.edges?.length || step.focus?.length)) fail(stepPath, 'requires at least one edge or focus node');
      array(step.checks ?? [], `${stepPath}.checks`).forEach((check, checkIndex) => {
        const checkPath = `${stepPath}.checks[${checkIndex}]`;
        object(check, checkPath);
        text(check.label, `${checkPath}.label`);
        if (typeof check.pass !== 'boolean') fail(`${checkPath}.pass`, 'expected a boolean');
        if (!check.pass && !['warning', 'failure', 'blocked'].includes(step.status)) fail(stepPath, 'failed checks require warning, failure or blocked status');
      });
      if (at === scenario.steps.length - 1) {
        if (!TERMINAL.includes(step.status)) fail(stepPath, 'last frame must be success, failure or blocked');
      } else if (TERMINAL.includes(step.status)) fail(stepPath, 'no frames may follow a terminal outcome');
    });
  });
  return model;
}

export function buildHtml(model) {
  validateModel(model);
  const template = readFileSync(new URL('../assets/playground.html', import.meta.url), 'utf8');
  // Escaping '<' also prevents a diagram label from closing the inert JSON script.
  const json = JSON.stringify(model).replace(/[<>&\u2028\u2029]/g, character =>
    `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`);
  return template.replace('<!-- ARCH_SIMULATION_MODEL -->', () => json);
}

function main(args) {
  const options = {};
  for (let index = 0; index < args.length; index++) {
    const arg = args[index];
    if (!['--model', '--out', '--check', '--force'].includes(arg) || Object.hasOwn(options, arg)) throw new Error(`Unknown or duplicate argument: ${arg}`);
    if (arg === '--check' || arg === '--force') options[arg] = true;
    else {
      const value = args[++index];
      if (!value || value.startsWith('--')) throw new Error(`Missing value for ${arg}`);
      options[arg] = value;
    }
  }
  if (!options['--model'] || (!options['--check'] && !options['--out'])) throw new Error('Usage: node render.mjs --model <model.json> [--check | --out <page.html>] [--force]');
  const input = resolve(options['--model']);
  const model = validateModel(JSON.parse(readFileSync(input, 'utf8')));
  if (options['--check']) {
    console.log(`Valid: ${model.nodes.length} components, ${model.edges.length} connections, ${model.scenarios.length} scenarios`);
    return;
  }
  const output = resolve(options['--out']);
  if (!/\.html?$/i.test(output)) throw new Error('Output must use an .html or .htm extension');
  if (output.toLowerCase() === input.toLowerCase() ||
      (existsSync(output) && realpathSync(output).toLowerCase() === realpathSync(input).toLowerCase())) throw new Error('Output must not replace the input model');
  const html = buildHtml(model);
  mkdirSync(dirname(output), { recursive: true });
  writeFileSync(output, html, { encoding: 'utf8', flag: options['--force'] ? 'w' : 'wx' });
  console.log(`Created ${output}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { main(process.argv.slice(2)); }
  catch (error) {
    console.error(`Architecture simulation: ${error.message}`);
    process.exitCode = 1;
  }
}
