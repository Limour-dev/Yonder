// Optional Linux browser smoke test: node --test tests/web-smoke.mjs
// Import suites here to keep Firefox trials sequential in a single test process.
import './web-smoke/realtime.mjs';
import './web-smoke/child-review.mjs';
import './web-smoke/journey.mjs';
