import fs from 'node:fs';
import { createClient, createAccount } from 'genlayer-js';
import { studionet } from 'genlayer-js/chains';
import { ensureGas, FAUCET_AMOUNT } from './lib.mjs';
const DIR = process.env.DEPLOY_DIR ?? '.';
const REPO = process.env.REPO_DIR ?? '..';

const KEY = DIR + '/.deploy.key';
const CODE = REPO + '/llm_erc20.py';
const OUT = DIR + '/deployment.json';
const HISTORY = DIR + '/deployments-history.json';

const account = createAccount(fs.readFileSync(KEY, 'utf8').trim());
const client = createClient({ chain: studionet, account });
console.log('deployer', account.address, 'gas', (await ensureGas({ account, client })).toString());

const est = await client.estimateTransactionFees({});
const fees = { feeValue: est.feeValue, distribution: est.distribution };
if (est.messageAllocations) fees.messageAllocations = est.messageAllocations;

const args = [1000000, 10000, 60, 1];
const hash = await client.deployContract({ code: fs.readFileSync(CODE, 'utf8'), args, fees });
const receipt = await client.waitForTransactionReceipt({ hash, waitUntil: 'decided', retries: 160, interval: 3000 });
const address = receipt.to_address ?? receipt.data?.contract_address ?? null;
console.log('deploy', hash, '->', address, 'status', receipt.status_name ?? receipt.status);

if (fs.existsSync(OUT)) {
  const prev = JSON.parse(fs.readFileSync(OUT, 'utf8'));
  const hist = fs.existsSync(HISTORY) ? JSON.parse(fs.readFileSync(HISTORY, 'utf8')) : [];
  hist.push({ ...prev, archived_at: new Date().toISOString() });
  fs.writeFileSync(HISTORY, JSON.stringify(hist, null, 2));
}
fs.writeFileSync(OUT, JSON.stringify({ hash, address, args, deployer: account.address, at: new Date().toISOString(), status: receipt.status_name ?? receipt.status }, null, 2));
console.log('saved', OUT);
