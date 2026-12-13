# Studio deployment and evidence scripts

These are the scripts that produced the on-chain section of `EVIDENCE.md`
(GenLayer Studio, chain 61999). They are archived as they ran; they are not a
library.

## Layout

| file | what it does |
|---|---|
| `lib.mjs` | client helpers: `loadActors`/`saveActors`, `clientFor`, `ensureGas`, `read`, `send`, `record` |
| `deploy3.mjs` | deploys the testnet instance (`1_000_000, 10_000, 60, 1`) |
| `deploy_prod.mjs` | deploys the production configuration (`1_000_000, 10_000, 1800, 0`) |
| `ev1.mjs` | E1 direct settlement + finality, E2 delegated settlement + confirm, E3 equivalent spellings |
| `ev2.mjs` | E4 forged settlement rollback, E5 spent-then-challenged ladder, E6 receivable repayment, E7 rejected spellings |
| `ev3.mjs` | E7b rejected checksum with its tx hash, E9 production instance reads |
| `checkinv.mjs` | E8 reads every balance back and asserts Σ spendable + Σ locked + insurance == `total_supply` |
| `verifyprod.mjs` | reads the production instance and shows `dev_forge_settlement` reverting there |
| `evidence.json` | the recorded runs, with timestamps and transaction hashes |
| `deployment-testnet.json`, `deployment-production.json` | address, deploy tx and constructor args |

## Reproducing

```sh
npm install genlayer-js@2.0.0-rc.3
node -e "import('genlayer-js').then(async ({generatePrivateKey}) => { require('fs').writeFileSync('.deploy.key', generatePrivateKey()) })"
node deploy3.mjs        # prints the address and writes deployment-testnet.json
node ev1.mjs            # E1-E3
node ev2.mjs            # E4-E7
node ev3.mjs            # E7b, E9
node checkinv.mjs       # E8
```

`DIR` (`DEPLOY_DIR`) and `REPO` (`REPO_DIR`) default to the current directory and
`..`; the scripts read `.deploy.key`, the contract source and the records from
there. `actors.json` (accounts B/C/D) is written by `ev1.mjs` on first run.

Keys are not in the repository: `.deploy.key` and `actors.json` are generated
locally and stay out of it. Studio gas is a testnet token; `ensureGas` tops
accounts up with `sim_fundAccount`.
