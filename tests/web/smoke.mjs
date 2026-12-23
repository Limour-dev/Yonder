// Optional Linux browser smoke test: node --test tests/web/smoke.mjs
// Import suites here to keep Firefox trials sequential in a single test process.
import './realtime.mjs';
import './child-review.mjs';
import './journey.mjs';
