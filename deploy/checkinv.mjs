import fs from 'node:fs';
import { loadActors, clientFor, read, record } from './lib.mjs';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const actors = loadActors();
const who = { A: clientFor(fs.readFileSync(DIR + '/.deploy.key', 'utf8').trim()) };
for (const n of ['B', 'C', 'D']) who[n] = clientFor(actors[n].pk);
const A = who.A.client;
const addr = (n) => who[n].account.address;

const supply = Number(await read(A, 'get_total_supply'));
const insurance = Number(await read(A, 'get_insurance'));
const rows = {};
let sum = insurance;
for (const n of ['A', 'B', 'C', 'D']) {
  const spendable = Number(await read(A, 'get_balance_of', [addr(n)]));
  const locked = Number(await read(A, 'get_locked_of', [addr(n)]));
  rows[n] = { address: addr(n), spendable, locked };
  sum += spendable + locked;
}
const out = { supply, insurance, rows, sum, invariantHolds: sum === supply };
console.log(JSON.stringify(out, null, 2));
record({ step: 'E8 supply invariant read back from chain', ...out });
if (!out.invariantHolds) {
  console.error('INVARIANT BROKEN');
  process.exit(1);
}
