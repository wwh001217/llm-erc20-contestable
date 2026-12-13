import fs from 'node:fs';
import { createClient, createAccount } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const KEY = DIR + '/.deploy.key';
const prod = JSON.parse(fs.readFileSync(DIR + '/deployment-prod.json', 'utf8'));
const account = createAccount(fs.readFileSync(KEY, 'utf8').trim());
const student = createClient({ chain: studionet, account });

const read = async (fn, args = []) => {
  const v = await student.readContract({ address: prod.address, functionName: fn, args });
  return typeof v === 'bigint' ? v.toString() : v;
};

console.log('prod address      :', prod.address);
console.log('challenge window  :', await read('get_challenge_window'));
console.log('insurance         :', await read('get_insurance'));
console.log('supply            :', await read('get_total_supply'));
console.log('minter            :', await read('get_minter'));

const est = await student.estimateTransactionFees({});
const fees = { feeValue: est.feeValue, distribution: est.distribution };
if (est.messageAllocations) fees.messageAllocations = est.messageAllocations;

try {
  const hash = await student.writeContract({
    address: prod.address,
    functionName: 'dev_forge_settlement',
    args: [account.address, 10],
    fees,
  });
  const receipt = await student.waitForTransactionReceipt({ hash, waitUntil: 'decided', retries: 160, interval: 3000 });
  console.log('dev_forge on production:', hash, 'status', receipt.status_name ?? receipt.status, 'result', receipt.txExecutionResultName);
} catch (e) {
  console.log('dev_forge on production threw:', String(e.message || e).slice(0, 200));
}

for (const url of [
  `https://explorer-studio.genlayer.com/address/${prod.address}`,
  `https://explorer-studio.genlayer.com/tx/${prod.hash}`,
  `https://explorer-studio.genlayer.com/transactions/${prod.hash}`,
]) {
  try {
    const r = await fetch(url, { redirect: 'follow' });
    console.log('URL', r.status, url);
  } catch (e) {
    console.log('URL ERR', url, String(e.message || e).slice(0, 80));
  }
}
