// CLI arguments shared by publishers and workers across the journey.
export const post = ['post', 'Test', '--reward', '200', '--deposit', '50', '--criteria', 'text'];
export const disputeTerms = ['--duration-seconds', '600'];
export const terms = [...disputeTerms, '--allow-subcontract'];
export const complex = [...terms, '--extension-seconds', '60'];
