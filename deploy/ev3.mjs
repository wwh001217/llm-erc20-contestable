import fs from 'node:fs';
import { createClient, createAccount } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
import { ADDR, clientFor, read, loadActors, record } from './lib.mjs';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const KEY = DIR + '/.deploy.key';
const A = clientFor(fs.readFileSync(KEY, 'utf8').trim());
const actors = loadActors();
const bAddr = clientFor(actors.B.pk).account.address;

// a mixed-case spelling whose EIP-55 checksum is wrong
let bad = null;
for (let i = 2; i < bAddr.length; i += 1) {
  const ch = bAddr[i];
  if (/[a-fA-F]/.test(ch)) {
    bad = bAddr.slice(0, i) + (ch === ch.toLowerCase() ? ch.toUpperCase() : ch.toLowerCase()) + bAddr.slice(i + 1);
    break;
  }
}

const est = await A.client.estimateTransactionFees({});
const fees = { feeValue: est.feeValue, distribution: est.distribution };
if (est.messageAllocations) fees.messageAllocations = est.messageAllocations;

const hash = await A.client.writeContract({ address: ADDR, functionName: 'transfer', args: [bad, 1], fees });
const receipt = await A.client.waitForTransactionReceipt({ hash, waitUntil: 'decided', retries: 160, interval: 3000 });

const entry = {
  step: 'E7b invalid EIP-55 checksum rejected (tx hash kept)',
  badSpelling: bad,
  hash,
  status: receipt.status_name ?? receipt.status,
  execution: receipt.txExecutionResultName,
  supplyAfter: await read(A.client, 'get_total_supply'),
};
console.log(JSON.stringify(entry, null, 1));
record(entry);

const prod = JSON.parse(fs.readFileSync(DIR + '/deployment-prod.json', 'utf8'));
const prodClient = createClient({ chain: studionet, account: createAccount(fs.readFileSync(KEY, 'utf8').trim()) });
const prodRead = async (fn) => {
  const v = await prodClient.readContract({ address: prod.address, functionName: fn, args: [] });
  return typeof v === 'bigint' ? v.toString() : v;
};
const prodInfo = {
  step: 'E9 production configuration instance',
  address: prod.address,
  deployHash: prod.hash,
  args: prod.args,
  challengeWindow: await prodRead('get_challenge_window'),
  insurance: await prodRead('get_insurance'),
  supply: await prodRead('get_total_supply'),
  minter: await prodRead('get_minter'),
  devForgeHash: '0xc828ac8b8c2e6a5e1265d4f65402643d1de8ddad9cc4e1669d731d1aaa4aa7c8',
};
console.log(JSON.stringify(prodInfo, null, 1));
record(prodInfo);
