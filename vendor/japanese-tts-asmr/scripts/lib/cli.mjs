/**
 * Shared CLI helpers: argument parsing, safe UTF-8 process execution, and symlink-safe ESM main guard.
 */

import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * Parse CLI argv using a declarative spec:
 *   { booleans: ['json', 'help'], values: ['asr'], repeatable: ['transcript'], defaults: { ... } }
 * When `values` is supplied, unknown `--flags` are rejected and value flags cannot silently swallow
 * another declared flag.
 */
export function parseArgs(argv, spec = {}) {
  const booleans = new Set(spec.booleans ?? []);
  const repeatable = new Set(spec.repeatable ?? []);
  const allowedValues = spec.values ? new Set([...spec.values, ...repeatable]) : null;
  const isKnownFlagToken = (token) => {
    if (!token.startsWith('--') || token === '--') return false;
    const eq = token.indexOf('=');
    const name = eq === -1 ? token.slice(2) : token.slice(2, eq);
    if (booleans.has(name)) return true;
    if (name.startsWith('no-') && booleans.has(name.slice(3))) return true;
    return allowedValues ? allowedValues.has(name) : false;
  };

  const flags = { ...(spec.defaults ?? {}) };
  for (const name of repeatable) {
    if (!Array.isArray(flags[name])) flags[name] = [];
  }
  const positionals = [];

  let endOfFlags = false;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (endOfFlags || !arg.startsWith('-') || arg === '-') {
      positionals.push(arg);
      continue;
    }
    if (arg === '--') {
      endOfFlags = true;
      continue;
    }
    if (arg === '-h') {
      flags.help = true;
      continue;
    }
    if (!arg.startsWith('--')) {
      throw new Error(`Unknown short flag: ${arg}`);
    }

    const eq = arg.indexOf('=');
    const rawName = eq === -1 ? arg.slice(2) : arg.slice(2, eq);
    const attached = eq === -1 ? undefined : arg.slice(eq + 1);

    if (rawName.startsWith('no-') && booleans.has(rawName.slice(3))) {
      if (attached !== undefined) {
        throw new Error(`Flag --${rawName} does not take a value`);
      }
      flags[rawName.slice(3)] = false;
      continue;
    }

    if (booleans.has(rawName)) {
      if (attached === undefined || attached === 'true') {
        flags[rawName] = true;
      } else if (attached === 'false') {
        flags[rawName] = false;
      } else {
        throw new Error(`Flag --${rawName} expects true or false, got "${attached}"`);
      }
      continue;
    }

    if (allowedValues && !allowedValues.has(rawName)) {
      throw new Error(`Unknown flag: --${rawName}`);
    }

    let value = attached;
    if (value === undefined) {
      if (i + 1 >= argv.length || isKnownFlagToken(argv[i + 1])) {
        throw new Error(`Flag --${rawName} requires a value`);
      }
      value = argv[++i];
    }

    if (repeatable.has(rawName)) {
      flags[rawName].push(value);
    } else {
      flags[rawName] = value;
    }
  }

  return { flags, positionals };
}

/**
 * Run an executable without a shell (UTF-8 safe on Windows PowerShell 5.1, prevents command injection).
 * Closes unused stdin so child processes never hang waiting for EOF, and attaches an stdin error
 * handler so early child exit during stdin writes does not trigger an uncaught exception.
 */
export function execFileAsync(command, args, opts = {}) {
  const allowedCodes = new Set(opts.allowExitCodes ?? []);
  return new Promise((resolve, reject) => {
    const child = execFile(
      command,
      args,
      {
        encoding: 'utf8',
        maxBuffer: opts.maxBuffer ?? 32 * 1024 * 1024,
        timeout: opts.timeout ?? 300_000,
        cwd: opts.cwd,
        env: opts.env,
        windowsHide: true,
      },
      (error, stdout, stderr) => {
        if (error) {
          if (typeof error.code === 'number' && allowedCodes.has(error.code)) {
            resolve({ stdout: stdout ?? '', stderr: stderr ?? '', exitCode: error.code });
            return;
          }
          const err = new Error(
            `${command} failed (exit ${error.code ?? 'unknown'}): ${(stderr || error.message).trim()}`
          );
          err.code = error.code;
          err.stdout = stdout ?? '';
          err.stderr = stderr ?? '';
          reject(err);
          return;
        }
        resolve({ stdout: stdout ?? '', stderr: stderr ?? '', exitCode: 0 });
      }
    );
    if (child.stdin) {
      child.stdin.on('error', () => {});
      if (opts.stdin !== undefined) {
        child.stdin.end(opts.stdin);
      } else {
        child.stdin.end();
      }
    }
  });
}

function safeRealpath(target) {
  try {
    return fs.realpathSync(target);
  } catch {
    return path.resolve(target);
  }
}

/** True when the current file is the Node.js CLI entry point (handles symlinked installs). */
export function isMainModule(metaUrl, argv1 = process.argv[1]) {
  if (!argv1) return false;
  const current = safeRealpath(fileURLToPath(metaUrl));
  const entry = safeRealpath(argv1);
  return process.platform === 'win32'
    ? current.toLowerCase() === entry.toLowerCase()
    : current === entry;
}

/* c8 ignore start -- thin CLI entry wrapper; sets exitCode so piped stdout drains cleanly */
export function runIfMain(metaUrl, mainFn) {
  if (!isMainModule(metaUrl)) return;
  Promise.resolve()
    .then(async () => {
      const code = await mainFn(process.argv.slice(2));
      if (typeof code === 'number' && code !== 0) process.exitCode = code;
    })
    .catch((err) => {
      console.error(`Error: ${err?.message ?? err}`);
      process.exitCode = 1;
    });
}
/* c8 ignore stop */
