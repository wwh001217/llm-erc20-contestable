import fs from 'node:fs';
import { createClient, createAccount } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

export const ADDR = JSON.parse(fs.readFileSync(DIR + '/deployment.json', 'utf8')).address;
const ACTORS_FILE = DIR + '/actors.json';
const EVIDENCE = DIR + '/evidence.json';

export function loadActors() {
  if (fs.existsSync(ACTORS_FILE)) return JSON.parse(fs.readFileSync(ACTORS_FILE, 'utf8'));
  return null;
}

export function saveActors(actors) {
  fs.writeFileSync(ACTORS_FILE, JSON.stringify(actors, null, 2), { mode: 0o600 });
}

export function clientFor(pk) {
  const account = createAccount(pk);
  return { account, client: createClient({ chain: studionet, account }) };
}

export const FAUCET_AMOUNT = '100000000000000000000'; // 1e20 wei per call

export async function ensureGas({ account, client }) {
  const bal = await client.getBalance({ address: account.address });
  if (bal > 10n ** 18n) return bal;
  await client.request({ method: 'sim_fundAccount', params: [account.address, FAUCET_AMOUNT] });
  return client.getBalance({ address: account.address });
}

export async function read(client, functionName, args = []) {
  const v = await client.readContract({ address: ADDR, functionName, args });
  return typeof v === 'bigint' ? v.toString() : v;
}

const FEE_CACHE = new WeakMap();

async function feeFor(client) {
  if (FEE_CACHE.has(client)) return FEE_CACHE.get(client);
  const est = await client.estimateTransactionFees({});
  const fees = { feeValue: est.feeValue, distribution: est.distribution };
  if (est.messageAllocations) fees.messageAllocations = est.messageAllocations;
  FEE_CACHE.set(client, fees);
  return fees;
}

export async function send(client, functionName, args = []) {
  const fees = await feeFor(client);
  const hash = await client.writeContract({ address: ADDR, functionName, args, fees });
  const receipt = await client.waitForTransactionReceipt({ hash, waitUntil: 'decided', retries: 160, interval: 3000 });
  const status = String(receipt.status_name ?? receipt.status ?? '');
  const exec = String(receipt.txExecutionResultName ?? '');
  if (/REVERT|ERROR|UNDETERMINED|TIMEOUT/i.test(status) || /ERROR/i.test(exec)) {
    const detail = JSON.stringify(receipt.result ?? receipt.data ?? {}, (_k, v) => (typeof v === 'bigint' ? v.toString() : v)).slice(0, 600);
    throw new Error(`${functionName} failed: status=${status} result=${receipt.txExecutionResultName} ${detail}`);
  }
  return { hash, receipt };
}

export async function txIdOf(client, receipt) {
  const direct = receipt.result?.calldata ?? receipt.result?.data ?? null;
  if (typeof direct === 'string' && direct.startsWith('tx-')) return direct;
  let n = 0;
  while (n < 200) {
    const rec = await read(client, 'get_tx', [`tx-${n}`]);
    if (!rec || rec === '') return `tx-${n - 1}`;
    n += 1;
  }
  throw new Error('tx counter scan failed');
}

export async function latestTxId(client) {
  let n = 0;
  while (n < 200) {
    const rec = await read(client, 'get_tx', [`tx-${n}`]);
    if (!rec || rec === '') return n === 0 ? null : `tx-${n - 1}`;
    n += 1;
  }
  throw new Error('tx counter scan failed');
}

export function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

export function record(entry) {
  const list = fs.existsSync(EVIDENCE) ? JSON.parse(fs.readFileSync(EVIDENCE, 'utf8')) : [];
  list.push({ at: new Date().toISOString(), ...entry });
  fs.writeFileSync(EVIDENCE, JSON.stringify(list, null, 2));
}
