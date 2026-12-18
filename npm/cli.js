#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const help = `multisim-mcp (Windows)

  multisim-mcp install [PowerShell installer options]
  multisim-mcp update  [PowerShell installer options]
  multisim-mcp --doctor
  multisim-mcp                 Start the installed MCP gateway over stdio

Requires activated Multisim 14.3 Patch 3, 64-bit Python 3.11+ and
32-bit CPython 3.12. Install once before connecting an MCP client.
Set MULTISIM_MCP_INSTALL_DIR to select an existing or custom installation.
Installer options: -Python64, -Python32, -MultisimPath.
`;

export function invocation(args, env = process.env, platform = process.platform) {
  if (platform !== 'win32') throw new Error('Multisim MCP requires Windows.');
  if (!env.MULTISIM_MCP_INSTALL_DIR && !env.LOCALAPPDATA) {
    throw new Error('Set MULTISIM_MCP_INSTALL_DIR to the installation directory.');
  }
  const directory = resolve(env.MULTISIM_MCP_INSTALL_DIR || join(env.LOCALAPPDATA, 'multisim-mcp'));
  const [command, ...options] = args;
  if (command === 'install' || command === 'update') {
    if (options.length % 2 || options.some((value, index) => index % 2 === 0 && !['-Python64', '-Python32', '-MultisimPath'].includes(value))) {
      throw new Error('Installer options must be -Python64, -Python32 or -MultisimPath followed by a path.');
    }
    return { executable: 'powershell.exe', args: ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', join(root, 'install.ps1'), ...options, '-InstallDir', directory] };
  }
  if (args.length && (command !== '--doctor' || options.length)) {
    throw new Error('Unknown command. Run multisim-mcp --help.');
  }
  const executable = join(directory, 'gateway', 'Scripts', 'multisim-unified-mcp.exe');
  const config = join(directory, 'multisim.local.toml');
  if (!existsSync(executable) || !existsSync(config)) {
    throw new Error(`Gateway not installed at ${directory}. Run npx -y multisim-mcp install first.`);
  }
  return { executable, args: ['--config', config, ...args] };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.length === 1 && ['--help', '-h'].includes(args[0])) {
    console.log(help);
  } else {
    try {
      const command = invocation(args);
      const child = spawn(command.executable, command.args, { stdio: 'inherit', windowsHide: true });
      child.once('error', error => {
        console.error(error.message);
        process.exitCode = 1;
      });
      child.once('exit', (code, signal) => { process.exitCode = signal ? 1 : (code ?? 1); });
      for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => child.kill(signal));
    } catch (error) {
      console.error(error.message);
      process.exitCode = 1;
    }
  }
}
