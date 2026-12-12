import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const configHome = process.env.CHITO_PHASE1_WRANGLER_CONFIG;
if (!configHome) {
  process.stderr.write('Set CHITO_PHASE1_WRANGLER_CONFIG to an isolated local config directory.\n');
  process.exit(2);
}

const mode = process.argv[2];
let args = process.argv.slice(3);
let stdin = undefined;
const inputFileFlag = args.indexOf('--input-file');
if (inputFileFlag !== -1) {
  const file = args[inputFileFlag + 1];
  if (!file) {
    process.stderr.write('Missing input file path.\n');
    process.exit(2);
  }
  stdin = readFileSync(file);
  args = args.filter((_, index) => index !== inputFileFlag && index !== inputFileFlag + 1);
}

const packageJson = JSON.parse(readFileSync(path.join(root, 'node_modules', 'wrangler', 'package.json'), 'utf8'));
const wranglerEntry = typeof packageJson.bin === 'string' ? packageJson.bin : packageJson.bin.wrangler;
const env = {
  ...process.env,
  XDG_CONFIG_HOME: configHome,
  WRANGLER_SEND_METRICS: 'false',
};
for (const name of [
  'CLOUDFLARE_API_TOKEN',
  'CLOUDFLARE_API_KEY',
  'CLOUDFLARE_EMAIL',
  'CLOUDFLARE_ACCOUNT_ID',
  'CLOUDFLARE_ZONE_ID',
]) delete env[name];

const result = spawnSync(process.execPath, [path.join(root, 'node_modules', 'wrangler', wranglerEntry), ...args], {
  cwd: root,
  env,
  input: stdin,
  encoding: 'utf8',
  maxBuffer: 8 * 1024 * 1024,
  windowsHide: true,
});

// Wrangler may print temporary API credentials and a bearer claim URL. Keep all
// raw CLI output in memory and emit only the selected non-secret result.
if (result.error || result.status !== 0) {
  const rawOutput = `${result.stdout ?? ''}\n${result.stderr ?? ''}`;
  const categories = [];
  if (/not authenticated|not logged in|authentication required|login required|please login|invalid api token/i.test(rawOutput)) {
    categories.push('no usable temporary authentication');
  }
  if (/api request failed|request to the cloudflare api.*failed|status code [45][0-9][0-9]/i.test(rawOutput)) {
    categories.push('Cloudflare API request failed');
  }
  if (/terms of service|privacy policy/i.test(rawOutput)) categories.push('terms step reported');
  if (/proof.?of.?work|challenge/i.test(rawOutput)) categories.push('temporary account challenge reported');
  if (/network|ENOTFOUND|ECONN|ETIMEDOUT|fetch failed/i.test(rawOutput)) categories.push('network failure reported');
  if (/unsupported|not supported|binding|database/i.test(rawOutput)) categories.push('configuration or resource binding failure reported');
  if (/account.?id|account_id|missing account|no account/i.test(rawOutput)) categories.push('account selection failed');
  if (/403|forbidden|permission denied|not permitted|authorization/i.test(rawOutput)) categories.push('authorization rejected');
  if (/could not|unable to|invalid request|failed to/i.test(rawOutput)) categories.push('command operation failed');
  const diagnostics = rawOutput
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0)
    .filter((line) => !/claim|token|secret|bearer|workers\.dev|account|https?:\/\/|global install.*cf|use it alongside cf|wrangler 4\./i.test(line))
    .map((line) => line
      .replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, '[id]')
      .replace(/[A-Za-z0-9_-]{40,}/g, '[redacted]')
      .replace(/\s+/g, ' ')
      .trim())
    .filter(Boolean)
    .slice(-4);
  const parts = [...new Set(categories)];
  if (diagnostics.length) parts.push(diagnostics.join(' | '));
  const detail = parts.length ? ` (${parts.join('; ')})` : '';
  process.stderr.write(`Wrangler command failed${detail}; raw output suppressed (exit ${result.status ?? 'spawn'}).\n`);
  process.exit(result.status || 1);
}

const output = `${result.stdout ?? ''}\n${result.stderr ?? ''}`;
if (mode === '--workers-url') {
  const url = output.match(/https:\/\/[a-z0-9-]+(?:\.[a-z0-9-]+)*\.workers\.dev/i)?.[0];
  if (!url) {
    process.stderr.write('Wrangler succeeded but did not report a workers.dev URL; raw output suppressed.\n');
    process.exit(3);
  }
  process.stdout.write(`${url}\n`);
} else if (mode === '--database-id') {
  const id = output.match(/database[_ ]id[^\r\n]*?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i)?.[1];
  if (!id) {
    process.stderr.write('Wrangler succeeded but did not report a D1 database ID; raw output suppressed.\n');
    process.exit(3);
  }
  process.stdout.write(`${id}\n`);
} else if (mode === '--auth-status') {
  if (/you are not authenticated|please run [`'" ]?wrangler login/i.test(output)) {
    process.stdout.write('unauthenticated\n');
  } else {
    process.stdout.write('authenticated through the isolated Wrangler configuration\n');
  }
} else {
  process.stdout.write('Wrangler command succeeded; raw output suppressed.\n');
}
