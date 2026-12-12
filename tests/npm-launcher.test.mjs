import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const metadata = JSON.parse(readFileSync(path.join(root, 'package.json'), 'utf8'));
const launcher = path.join(root, 'bin/doorbell.mjs');

test('npm command reports the published package version without client access', () => {
  const result = spawnSync(process.execPath, [launcher, '--version'], { encoding: 'utf8' });
  assert.equal(result.status, 0);
  assert.equal(result.stdout.trim(), `gemini-doorbell ${metadata.version}`);
});

test('npm command forwards public options to the native CLI', () => {
  const result = spawnSync(process.execPath, [launcher, '--help'], { encoding: 'utf8' });
  assert.equal(result.status, 0);
  assert.match(result.stdout, /--input/);
  assert.match(result.stdout, /--no-config/);
  assert.doesNotMatch(result.stdout + result.stderr, /Traceback|ZENCRYPTEDPROTOBYTES/);
});

test('npm publication includes only declared runtime files', () => {
  assert.equal(metadata.publishConfig.registry, 'https://registry.npmjs.org');
  assert.equal(metadata.publishConfig.access, 'public');
  assert.equal(metadata.author, undefined);
  assert.deepEqual(Object.keys(metadata.dependencies), ['ajv']);
  assert.ok(metadata.files.every(file => !/evidence|acceptance|\.log|\.npmrc/.test(file)));
});
