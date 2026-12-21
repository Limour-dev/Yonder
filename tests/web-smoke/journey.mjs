import {test} from 'node:test';
import {trial} from './trial.mjs';
import {tradeRoles} from './journey/roles.mjs';
import {collaborate} from './journey/collaboration.mjs';
import {subcontract} from './journey/subcontract.mjs';
import {shareLessons} from './journey/citations.mjs';
import {resolveDisputes} from './journey/disputes.mjs';
import {checkRetakes} from './journey/retakes.mjs';

// Keep one trial: later steps rely on earlier jobs, balances and the current browser page.
test('Web ↔ CLI: both roles, lost response, private text, directed offers, timed subcontracting and Q&A with library citations', {timeout: 90000}, async t => {
  const clients = await trial(t);
  const balance = who => clients.cli(['wallet'], '', who).available_g;
  const members = await tradeRoles(clients);
  await collaborate(clients, members);
  await subcontract(clients, members.key, balance);
  await shareLessons(clients);
  await resolveDisputes(clients, members);
  await checkRetakes(clients, balance);
});
