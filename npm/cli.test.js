import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { invocation } from './cli.js';

test('install and update reuse the installer and persistent directory', () => {
  const directory = join(tmpdir(), 'Multisim test install');
  const env = { MULTISIM_MCP_INSTALL_DIR: directory };
  for (const action of ['install', 'update']) {
    const command = invocation([action, '-Python32', 'C:\\Python 32\\python.exe'], env, 'win32');
    assert.equal(command.executable, 'powershell.exe');
    assert.deepEqual(command.args.slice(-4), ['-Python32', 'C:\\Python 32\\python.exe', '-InstallDir', directory]);
  }
  assert.throws(() => invocation(['install', '-InstallDir', 'elsewhere'], env, 'win32'), /Installer options/);
});

test('launch and doctor share configuration and preserve paths with spaces', () => {
  const directory = mkdtempSync(join(tmpdir(), 'Multisim MCP '));
  try {
    const env = { MULTISIM_MCP_INSTALL_DIR: directory };
    assert.throws(() => invocation([], env, 'win32'), /not installed/);
    const bin = join(directory, 'gateway', 'Scripts');
    mkdirSync(bin, { recursive: true });
    const executable = join(bin, 'multisim-unified-mcp.exe');
    const config = join(directory, 'multisim.local.toml');
    writeFileSync(executable, '');
    writeFileSync(config, '');
    assert.deepEqual(invocation([], env, 'win32'), { executable, args: ['--config', config] });
    assert.deepEqual(invocation(['--doctor'], env, 'win32').args, ['--config', config, '--doctor']);
    assert.throws(() => invocation([], env, 'linux'), /requires Windows/);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});
