#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const arguments_ = process.argv.slice(2);
if (arguments_.length === 1 && arguments_[0] === '--version') {
  try {
    const metadata = JSON.parse(readFileSync(path.join(root, 'package.json'), 'utf8'));
    process.stdout.write(`gemini-doorbell ${metadata.version}\n`);
  } catch {
    process.stderr.write('gemini-doorbell: Package installation is incomplete. Reinstall the package.\n');
    process.exitCode = 1;
  }
} else {
  const child = spawn('/usr/bin/python3', ['-B', path.join(root, 'doorbell'), ...arguments_], {
    stdio: 'inherit',
  });
  child.on('error', () => {
    process.stderr.write('gemini-doorbell: Apple Command Line Tools with Python 3 are required.\n');
    process.exitCode = 1;
  });
  child.on('exit', (code, signal) => {
    process.exitCode = code ?? (signal === 'SIGINT' ? 130 : 1);
  });
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => child.kill(signal));
  }
}
