#ifndef YONDER_CQ_H
#define YONDER_CQ_H

#include <stddef.h>

/* Packed graph of `words` ints: variable count, head width, head terms,
 * then `count` rows (predicate, width, terms...). Predicates are in [0,count),
 * variables in [0,variable count); higher nonnegative terms are ordered constants.
 * Output arrays have `count` entries. Deadline: CLOCK_MONOTONIC seconds.
 * Returns 0 on completion, 1 on timeout, -1 for unsupported input or allocation
 * failure. No graph pointers are retained. */
/* targets starts as an idempotent occurrence map (identity for a fresh search).
 * Execution fixes row zero. Even on timeout all completed folds are returned. */
int cq_reduce_v1(const int *graph, size_t words, int count, int *targets,
                 int execution, double deadline);

/* Supply distinct rows sorted by predicate. On success, order is a permutation
 * giving the least first-occurrence labeling after the ordered head. */
int cq_order_v1(const int *graph, size_t words, int count, int *order, double deadline);

#endif
