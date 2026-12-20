// Optional Linux browser smoke test: node --test tests/web-smoke.mjs
// Run one topic directly, e.g. node --test tests/web-smoke/polls.mjs.
// Import suites here to keep Firefox trials sequential in a single test process.
import './web-smoke/chat.mjs';
import './web-smoke/realtime.mjs';
import './web-smoke/spaces.mjs';
import './web-smoke/peers.mjs';
import './web-smoke/polls.mjs';
import './web-smoke/market.mjs';
import './web-smoke/account.mjs';
import './web-smoke/navigation.mjs';
import './web-smoke/arbitration.mjs';
import './web-smoke/delivery.mjs';
import './web-smoke/child-review.mjs';
import './web-smoke/board.mjs';
import './web-smoke/spending.mjs';
import './web-smoke/journey.mjs';
import './web-smoke/library.mjs';
