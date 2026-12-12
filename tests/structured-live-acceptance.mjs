// Opt-in acceptance through public commands; synthetic prompts and external evidence only.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdir, realpath, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = await realpath(path.dirname(path.dirname(fileURLToPath(import.meta.url))));
const args = process.argv.slice(2);
const commands = [];
let output;
for (let index = 0; index < args.length; index += 2) {
  if (!args[index + 1] || !['--output', '--command'].includes(args[index])) {
    process.stderr.write('Use an external --output directory and optional --command paths.\n');
    process.exit(2);
  }
  if (args[index] === '--output') output = path.resolve(args[index + 1]);
  else commands.push(path.resolve(args[index + 1]));
}
if (!output || output === root || output.startsWith(root + path.sep)) {
  process.stderr.write('Keep structured acceptance evidence outside the checkout.\n');
  process.exit(2);
}
await mkdir(output, { recursive: true, mode: 0o700 });
output = await realpath(output);
if (output === root || output.startsWith(root + path.sep)) process.exit(2);
if (!commands.length) commands.push(path.join(root, 'doorbell'));
const runId = randomUUID();
let nextCommand = 0;
const summaries = [];
const judge = { type: 'object', additionalProperties: false,
  required: ['decision', 'target_chunk_ids', 'guidance', 'reason'],
  properties: { decision: { type: 'string', enum: ['keep', 'revise_text', 'adjust_boundary'] },
    target_chunk_ids: { type: 'array', items: { type: 'string' } }, guidance: { type: 'string' }, reason: { type: 'string' } } };
const nullable = { type: 'object', required: ['translation'], additionalProperties: false,
  properties: { translation: { anyOf: [{ type: 'string' }, { type: 'null' }] } } };
function invoke(options, prompt) {
  const command = commands[nextCommand++ % commands.length];
  return new Promise((resolve, reject) => {
    const child = spawn(command, ['--no-config', '--json', '--diagnostics', '--timeout', '60', ...options], { stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '';
    child.stdout.on('data', data => { stdout += data; });
    child.stderr.on('data', data => { stderr += data; });
    child.on('error', reject);
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error); });
    child.on('exit', status => {
      try { resolve({ status, data: JSON.parse(stdout), stderr }); }
      catch { reject(new Error('invalid_cli_json')); }
    });
    child.stdin.end(prompt ?? '');
  });
}
async function record(name, result) {
  await writeFile(path.join(output, name + '.json'), JSON.stringify(result.data, null, 2) + '\n', { mode: 0o600 });
}
function success(result) {
  assert.equal(result.status, 0);
  assert.equal(result.stderr, '');
  assert.equal(result.data.diagnostics.assistant_state, 'complete');
  assert.equal(result.data.diagnostics.response_json_valid, true);
  assert.equal(result.data.diagnostics.response_schema_valid, true);
  assert.ok(['neon', 'hydrogen', 'carbon'].includes(result.data.model));
}
function summarize(name, result) {
  const summary = { case: name, passed: true, model: result.data.model, thinking: result.data.thinking,
    error_code: result.data.error?.code, diagnostics: result.data.diagnostics };
  summaries.push(summary);
  process.stdout.write(JSON.stringify(summary) + '\n');
}
let activeCase = 'judge';
try {
  const judgeFile = path.join(output, 'synthetic-judge-schema.json');
  const nullableFile = path.join(output, 'synthetic-nullable-schema.json');
  const falseFile = path.join(output, 'synthetic-false-schema.json');
  await writeFile(judgeFile, JSON.stringify(judge), { mode: 0o600 });
  await writeFile(nullableFile, JSON.stringify(nullable), { mode: 0o600 });
  await writeFile(falseFile, 'false', { mode: 0o600 });
  let result = await invoke(['--response-schema', judgeFile], `Synthetic Judge acceptance ${runId}. Evaluate only subtitle s1: source "The door is open."; translation "门开着。". Return the keep decision, target_chunk_ids ["s1"], an empty guidance string and a brief Chinese reason.`);
  await record(activeCase, result);
  success(result);
  assert.deepEqual(Object.keys(result.data.data).sort(), ['decision', 'guidance', 'reason', 'target_chunk_ids']);
  assert.equal(result.data.data.decision, 'keep');
  assert.deepEqual(result.data.data.target_chunk_ids, ['s1']);
  assert.equal(typeof result.data.data.guidance, 'string');
  assert.equal(typeof result.data.data.reason, 'string');
  summarize(activeCase, result);
  activeCase = 'nullable';
  result = await invoke(['--response-schema', nullableFile], `Synthetic nullable acceptance ${runId}. The source subtitle is intentionally unavailable. Return an object with translation set to null.`);
  await record(activeCase, result);
  success(result);
  assert.deepEqual(result.data.data, { translation: null });
  summarize(activeCase, result);
  activeCase = 'invalid-structured-reply';
  result = await invoke(['--response-schema', falseFile], `Synthetic failure acceptance ${runId}. Return the JSON object {"synthetic":true}.`);
  await record(activeCase, result);
  assert.equal(result.status, 1);
  assert.ok(['invalid_response_json', 'response_schema_mismatch'].includes(result.data.error.code));
  assert.equal(result.data.diagnostics.assistant_state, 'complete');
  assert.match(result.data.error.resume_token, /^[a-f0-9]{32}$/);
  assert.equal(result.data.data, undefined);
  summarize(activeCase, result);
  const token = result.data.error.resume_token;
  const failure = result.data.error.code;
  activeCase = 'resume-invalid-reply';
  result = await invoke(['--response-schema', falseFile, '--resume', token]);
  await record(activeCase, result);
  assert.equal(result.status, 1);
  assert.equal(result.data.error.code, failure);
  assert.equal(result.data.error.resume_token, token);
  assert.equal(result.data.diagnostics.assistant_state, 'complete');
  summarize(activeCase, result);
  await writeFile(path.join(output, 'summary.json'), JSON.stringify(summaries, null, 2) + '\n', { mode: 0o600 });
} catch {
  process.stderr.write(`Structured native acceptance failed in case: ${activeCase}. Inspect the external evidence locally.\n`);
  process.exitCode = 1;
}
