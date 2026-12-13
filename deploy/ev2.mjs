import fs from 'node:fs';
import { loadActors, clientFor, ensureGas, read, send, latestTxId, sleep, record } from './lib.mjs';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const DEPLOY_KEY = DIR + '/.deploy.key';
const actors = loadActors();
const who = { A: clientFor(fs.readFileSync(DEPLOY_KEY, 'utf8').trim()) };
for (const name of ['B', 'C', 'D']) who[name] = clientFor(actors[name].pk);
for (const [, w] of Object.entries(who)) await ensureGas(w);

const A = who.A.client;
const B = who.B.client;
const C = who.C.client;
const D = who.D.client;
const addr = (n) => who[n].account.address;
const show = (o) => JSON.stringify(o, (_k, v) => (typeof v === 'bigint' ? v.toString() : v));

// E4 — forged settlement, challenged before finality: escrow reversal
console.log('\n== E4 forged settlement -> rollback from escrow ==');
const e4_before = { balA: await read(A, 'get_balance_of', [addr('A')]), lockedB: await read(A, 'get_locked_of', [addr('B')]) };
const e4 = await send(A, 'dev_forge_settlement', [addr('B'), 30]);
const e4_id = await latestTxId(A);
const e4_rec = JSON.parse(await read(A, 'get_tx', [e4_id]));
const e4ch = await send(A, 'challenge_transfer', [e4_id]);
const e4_after_rec = JSON.parse(await read(A, 'get_tx', [e4_id]));
const e4_summary = {
  forgeHash: e4.hash,
  challengeHash: e4ch.hash,
  tx: e4_id,
  forgedPreconditionBalance: e4_rec.preconditions.sender_balance_before,
  forgedAmount: e4_rec.amount,
  status: e4_after_rec.status,
  verdict: e4_after_rec.verdict,
  recovery: e4_after_rec.recovery,
  balA: await read(A, 'get_balance_of', [addr('A')]),
  lockedB: await read(A, 'get_locked_of', [addr('B')]),
};
console.log(show(e4_summary));
record({ step: 'E4 forged settlement -> escrow rollback', before: e4_before, ...e4_summary });

// E5 — the hard case: finality, onward spending, then a late challenge
console.log('\n== E5 spent-then-challenged: finality + onward spend + late challenge ==');
const e5 = await send(A, 'dev_forge_settlement', [addr('C'), 20000]);
const e5_id = await latestTxId(A);
console.log('forged', e5_id, 'waiting 65s...');
await sleep(65000);
const e5f = await send(A, 'finalize', [e5_id]);
const cBalAfterFinalize = await read(A, 'get_balance_of', [addr('C')]);
const e5b = await send(C, 'transfer', [addr('D'), 19900]);
const e5b_id = await latestTxId(A);
console.log('C spent', e5b_id, 'waiting 65s...');
await sleep(65000);
const e5bf = await send(C, 'finalize', [e5b_id]);
const preChallenge = {
  balC: await read(A, 'get_balance_of', [addr('C')]),
  balD: await read(A, 'get_balance_of', [addr('D')]),
};
const e5ch = await send(A, 'challenge_transfer', [e5_id]);
const e5_rec = JSON.parse(await read(A, 'get_tx', [e5_id]));
const e5_summary = {
  forgeHash: e5.hash,
  finalizeHash: e5f.hash,
  onwardSpendHash: e5b.hash,
  onwardFinalizeHash: e5bf.hash,
  lateChallengeHash: e5ch.hash,
  tx: e5_id,
  onwardTx: e5b_id,
  balCAfterFinalize: cBalAfterFinalize,
  preChallenge,
  status: e5_rec.status,
  verdict: e5_rec.verdict,
  recovery: e5_rec.recovery,
  after: {
    balA: await read(A, 'get_balance_of', [addr('A')]),
    balC: await read(A, 'get_balance_of', [addr('C')]),
    balD: await read(A, 'get_balance_of', [addr('D')]),
    insurance: await read(A, 'get_insurance'),
    receivableCtoA: await read(A, 'get_receivable', [addr('C'), addr('A')]),
  },
};
console.log(show(e5_summary));
record({ step: 'E5 spent-then-challenged rollback (recovery ladder)', ...e5_summary });

// E6 — the receivable is repaid by the next inflow
console.log('\n== E6 receivable repaid by the next inflow ==');
const e6 = await send(A, 'transfer', [addr('C'), 10000]);
const e6_id = await latestTxId(A);
await sleep(65000);
const e6f = await send(A, 'finalize', [e6_id]);
const e6_summary = {
  settleHash: e6.hash,
  finalizeHash: e6f.hash,
  tx: e6_id,
  after: {
    balA: await read(A, 'get_balance_of', [addr('A')]),
    balC: await read(A, 'get_balance_of', [addr('C')]),
    receivableCtoA: await read(A, 'get_receivable', [addr('C'), addr('A')]),
    supply: await read(A, 'get_total_supply'),
  },
};
console.log(show(e6_summary));
record({ step: 'E6 receivable repayment on inflow', ...e6_summary });

// E7 — invalid address spellings are rejected onchain
console.log('\n== E7 invalid spellings rejected ==');
const good = addr('B');
let bad = null;
for (let i = 2; i < good.length; i += 1) {
  const ch = good[i];
  if (/[a-fA-F]/.test(ch)) {
    bad = good.slice(0, i) + (ch === ch.toLowerCase() ? ch.toUpperCase() : ch.toLowerCase()) + good.slice(i + 1);
    break;
  }
}
const attempts = [];
for (const candidate of [bad, '0x' + '00'.repeat(20), '0x1234'].filter(Boolean)) {
  try {
    await send(A, 'transfer', [candidate, 1]);
    attempts.push({ candidate, result: 'ACCEPTED (unexpected)' });
  } catch (e) {
    attempts.push({ candidate, result: String(e.message || e).slice(0, 240) });
  }
}
console.log(show(attempts));
record({ step: 'E7 invalid address spellings rejected', attempts, supply: await read(A, 'get_total_supply') });

console.log('\ndone phase 2');
