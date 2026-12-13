import fs from 'node:fs';
import { generatePrivateKey, createAccount } from 'genlayer-js';
import { loadActors, saveActors, clientFor, ensureGas, read, send, latestTxId, sleep, record } from './lib.mjs';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const DEPLOY_KEY = DIR + '/.deploy.key';

let actors = loadActors();
if (!actors) {
  actors = {};
  for (const name of ['B', 'C', 'D']) actors[name] = { pk: generatePrivateKey() };
  saveActors(actors);
  console.log('generated actors B, C, D');
}

const who = { A: clientFor(fs.readFileSync(DEPLOY_KEY, 'utf8').trim()) };
for (const name of ['B', 'C', 'D']) who[name] = clientFor(actors[name].pk);

for (const [name, w] of Object.entries(who)) {
  console.log(name, w.account.address, 'gas', (await ensureGas(w)).toString());
}
const A = who.A.client;
const B = who.B.client;
const C = who.C.client;
const addr = (n) => who[n].account.address;

const show = (o) => JSON.stringify(o, (_k, v) => (typeof v === 'bigint' ? v.toString() : v));

// E1 — direct settlement: provisional credit, then finality makes it spendable
console.log('\n== E1 direct settlement -> finalize ==');
const e1_before = { lockedB: await read(A, 'get_locked_of', [addr('B')]), balB: await read(A, 'get_balance_of', [addr('B')]) };
const e1 = await send(A, 'transfer', [addr('B'), 100]);
const e1_id = await latestTxId(A);
const e1_mid = { tx: e1_id, lockedB: await read(A, 'get_locked_of', [addr('B')]), balB: await read(A, 'get_balance_of', [addr('B')]) };
console.log('settled', e1_id, show(e1_mid));
console.log('waiting 65s for the challenge window...');
await sleep(65000);
const e1f = await send(A, 'finalize', [e1_id]);
const e1_after = {
  status: JSON.parse(await read(A, 'get_tx', [e1_id])).status,
  lockedB: await read(A, 'get_locked_of', [addr('B')]),
  balB: await read(A, 'get_balance_of', [addr('B')]),
};
console.log('finalized', show(e1_after));
record({ step: 'E1 direct settlement + finalize', tx: e1_id, settleHash: e1.hash, finalizeHash: e1f.hash, before: e1_before, mid: e1_mid, after: e1_after });

// E2 — delegated settlement recorded, then adjudicated to confirm
console.log('\n== E2 transfer_from (delegated) -> challenge -> confirm ==');
const e2a = await send(A, 'approve', [addr('C'), 500]);
const allowBefore = await read(A, 'get_allowance', [addr('A'), addr('C')]);
const e2 = await send(C, 'transfer_from', [addr('A'), addr('B'), 200]);
const e2_id = await latestTxId(A);
const e2_rec = JSON.parse(await read(A, 'get_tx', [e2_id]));
const allowAfterReserve = await read(A, 'get_allowance', [addr('A'), addr('C')]);
const e2ch = await send(C, 'challenge_transfer', [e2_id]);
const e2_after = JSON.parse(await read(A, 'get_tx', [e2_id]));
const allowAfterConfirm = await read(A, 'get_allowance', [addr('A'), addr('C')]);
const e2_summary = {
  approveHash: e2a.hash,
  settleHash: e2.hash,
  challengeHash: e2ch.hash,
  tx: e2_id,
  operator: e2_rec.operator,
  allowanceReserved: e2_rec.allowance_reserved,
  allowanceBefore: allowBefore,
  allowanceAfterReserve: allowAfterReserve,
  allowanceAfterConfirm: allowAfterConfirm,
  status: e2_after.status,
  finalized: e2_after.finalized,
  verdict: e2_after.verdict,
  balB: await read(A, 'get_balance_of', [addr('B')]),
  lockedB: await read(A, 'get_locked_of', [addr('B')]),
};
console.log(show(e2_summary));
record({ step: 'E2 delegated settlement + LLM confirm', ...e2_summary });

// E3 — address spellings: uppercase and lowercase are one account
console.log('\n== E3 address spellings ==');
const lower = addr('B').toLowerCase();
const upper = '0x' + addr('B').slice(2).toUpperCase();
const e3 = await send(A, 'transfer', [upper, 50]);
const e3_id = await latestTxId(A);
const e3_summary = {
  settleHash: e3.hash,
  tx: e3_id,
  spellingSent: upper,
  lockedLower: await read(A, 'get_locked_of', [lower]),
  lockedUpper: await read(A, 'get_locked_of', [upper]),
  lockedMixedInput: await read(A, 'get_locked_of', [addr('B')]),
};
console.log(show(e3_summary));
record({ step: 'E3 equivalent address spellings', ...e3_summary });

console.log('\ndone phase 1');
