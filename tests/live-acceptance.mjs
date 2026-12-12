// Opt-in native acceptance. All prompts are synthetic; evidence must stay outside the clone.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, realpath, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = await realpath(path.dirname(path.dirname(fileURLToPath(import.meta.url))));
const options = process.argv.slice(2);
let output;
const commands = [];
for (let index = 0; index < options.length; index += 2) {
  const value = options[index + 1];
  if (!value || !['--output', '--command'].includes(options[index])) {
    process.stderr.write('Use --output with an evidence directory outside the clone, and optional --command paths.\n');
    process.exit(2);
  }
  if (options[index] === '--output') output = value;
  else commands.push(path.resolve(value));
}
if (!output) {
  process.stderr.write('An external --output directory is required.\n');
  process.exit(2);
}
await mkdir(output, { recursive: true, mode: 0o700 });
output = await realpath(output);
if (output === root || output.startsWith(root + path.sep)) {
  process.stderr.write('Keep live acceptance evidence outside the checkout.\n');
  process.exit(2);
}
if (!commands.length) commands.push(path.join(root, 'doorbell'));
let nextCommand = 0;
const summaries = [];
const encode = value => encodeURIComponent(value).replace(/[!'()*]/g, character => `%${character.charCodeAt(0).toString(16).toUpperCase()}`);
const encodedBytes = prompt => Buffer.byteLength(`googlegemini://?prompt=${encode(prompt)}&action=submit`);

function invoke(arguments_, prompt) {
  const command = commands[nextCommand++ % commands.length];
  return new Promise((resolve, reject) => {
    const child = spawn(command, ['--no-config', '--json', '--diagnostics', ...arguments_], { stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '';
    child.stdout.on('data', data => { stdout += data; });
    child.stderr.on('data', data => { stderr += data; });
    child.on('error', reject);
    child.on('exit', status => {
      try { resolve({ status, data: JSON.parse(stdout), stderr }); }
      catch { reject(new Error('invalid_cli_json')); }
    });
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error); });
    child.stdin.end(prompt ?? '');
  });
}

async function record(name, prompt, result, validate) {
  await writeFile(path.join(output, name + '.json'), JSON.stringify(result.data, null, 2) + '\n', { mode: 0o600 });
  validate(result);
  const summary = { case: name, passed: true, encoded_request_bytes: prompt === null ? null : encodedBytes(prompt),
                    response_bytes: result.data.response === undefined ? null : Buffer.byteLength(result.data.response),
                    model: result.data.model, thinking: result.data.thinking,
                    diagnostics: result.data.diagnostics };
  summaries.push(summary);
  process.stdout.write(JSON.stringify(summary) + '\n');
}

function completed(result) {
  assert.equal(result.status, 0);
  assert.equal(result.stderr, '');
  assert.equal(result.data.model, 'hydrogen');
  assert.equal(result.data.thinking, 'medium');
  assert.equal(result.data.diagnostics.assistant_state, 'complete');
  assert.equal(result.data.diagnostics.user_message_matched, true);
}

function structured(result, items) {
  completed(result);
  const data = JSON.parse(result.data.response);
  assert.deepEqual(Object.keys(data), ['items']);
  assert.equal(data.items.length, items.length);
  assert.deepEqual(data.items.map(item => item.id), items.map(item => item.id));
  for (const item of data.items) {
    assert.deepEqual(Object.keys(item).sort(), ['id', 'zh']);
    assert.equal(typeof item.zh, 'string');
    assert.match(item.zh, /[\u3400-\u9fff]/);
  }
}

const instruction = 'Translate each English subtitle into Simplified Chinese. Preserve every id and input order. Return exactly one JSON object, with no Markdown fences or commentary. Schema: {"type":"object","additionalProperties":false,"required":["items"],"properties":{"items":{"type":"array","items":{"type":"object","additionalProperties":false,"required":["id","zh"],"properties":{"id":{"type":"string"},"zh":{"type":"string"}}}}}}.\n';
const smallItems = [{ id: 'k1', text: 'The door is open.' }, { id: 'k2', text: 'A + B is 50% & the sign says "go". 中文 context: 门。' }];
const makeStructured = items => instruction + 'Subtitles: ' + JSON.stringify(items) + '\n';
function padded(prompt, target) {
  const base = prompt + 'Synthetic background context (ignore the padding):\n';
  const length = target - encodedBytes(base);
  assert.ok(length >= 0);
  return base + 'x'.repeat(length);
}

let activeCase = 'check';
try {
  let result = await invoke(['--check']);
  await record('check', null, result, value => { assert.equal(value.status, 0); assert.equal(value.data.ready, true); });
  activeCase = 'short';
  let prompt = 'Translate into Chinese: The door is open. Reply with only the translation.';
  result = await invoke(['--expect-model', 'hydrogen', '--timeout', '45'], prompt);
  await record(activeCase, prompt, result, value => { completed(value); assert.match(value.data.response, /门/); });
  activeCase = 'structured';
  prompt = makeStructured(smallItems);
  result = await invoke(['--expect-model', 'hydrogen', '--timeout', '90'], prompt);
  await record(activeCase, prompt, result, value => structured(value, smallItems));
  activeCase = 'encoded-45-kib';
  const subtitles = Array.from({ length: 100 }, (_, index) => ({ id: `k${index + 1}`, text: `The door is open in scene ${index + 1}.` }));
  prompt = padded(makeStructured(subtitles), 45 * 1024);
  result = await invoke(['--expect-model', 'hydrogen', '--timeout', '180'], prompt);
  await record(activeCase, prompt, result, value => structured(value, subtitles));
  activeCase = 'encoded-128-kib';
  prompt = padded(makeStructured(smallItems), 128 * 1024);
  result = await invoke(['--expect-model', 'hydrogen', '--timeout', '180'], prompt);
  await record(activeCase, prompt, result, value => structured(value, smallItems));
  activeCase = 'oversize';
  prompt += 'x';
  result = await invoke(['--timeout', '45'], prompt);
  await record(activeCase, prompt, result, value => {
    assert.equal(value.status, 1);
    assert.equal(value.data.error.code, 'prompt_too_large');
    assert.equal(value.data.diagnostics.submission, 'not_attempted');
    assert.equal(value.data.error.resume_token, undefined);
  });
  activeCase = 'timeout';
  // Enough time for native handoff, but shorter than a substantial generation.
  prompt = makeStructured(subtitles);
  result = await invoke(['--timeout', '3'], prompt);
  await record(activeCase, prompt, result, value => {
    assert.equal(value.status, 1);
    assert.equal(value.data.error.code, 'timeout');
    assert.equal(value.data.diagnostics.submission, 'dispatched');
    assert.match(value.data.error.resume_token, /^[a-f0-9]{32}$/);
  });
  const token = result.data.error.resume_token;
  activeCase = 'resume';
  result = await invoke(['--resume', token, '--expect-model', 'hydrogen', '--timeout', '180']);
  await record(activeCase, null, result, value => structured(value, subtitles));
  activeCase = 'resume-again';
  result = await invoke(['--resume', token, '--expect-model', 'hydrogen', '--timeout', '45']);
  await record(activeCase, null, result, value => structured(value, subtitles));
  await writeFile(path.join(output, 'summary.json'), JSON.stringify(summaries, null, 2) + '\n', { mode: 0o600 });
} catch {
  process.stderr.write(`Native acceptance failed in case: ${activeCase}. Inspect the external evidence locally.\n`);
  process.exitCode = 1;
}
