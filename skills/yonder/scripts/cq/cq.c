#define _POSIX_C_SOURCE 200809L
#include "cq.h"
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    const int *terms;
    int width, pred, next;
} Row;

typedef struct {
    int first, live;
} Group;

typedef struct Use {
    int row;
    struct Use *next;
} Use;

typedef struct {
    int count, vars, used;
    Row head, *rows;
    Group *groups;
    int *env, *trail;
    Use **uses, *links;
    double deadline;
} Search;

static bool expired(const Search *s) {
    struct timespec now;
    return clock_gettime(CLOCK_MONOTONIC, &now) != 0 ||
           now.tv_sec + now.tv_nsec * 1e-9 >= s->deadline;
}

/* Bound all allocations and validate row shapes before using any term as an index. */
static bool init(Search *s, const int *data, size_t words, int n, double deadline) {
    if (!data || n < 1 || n > 131072 || words < 2 || words > 1048576 ||
        data[0] < 0 || data[0] > 1048576 || !(deadline > 0)) return false;
    s->count = n;
    s->vars = data[0];
    s->deadline = deadline;
    s->rows = calloc(n, sizeof(Row));
    s->groups = calloc(n, sizeof(Group));
    s->env = calloc(s->vars + 1, sizeof(int));
    s->trail = calloc(s->vars + 1, sizeof(int));
    if (!s->rows || !s->groups || !s->env || !s->trail) return false;
    for (int i = 0; i < s->vars; ++i) s->env[i] = -1;
    for (int i = 0; i < n; ++i) s->groups[i].first = -1;
    size_t pos = 0;
    for (int i = -1; i < n; ++i) {
        if (words - pos < 2) return false;
        int p = data[pos++], width = data[pos++];
        if (width < 0 || (size_t)width > words - pos) return false;
        Row r = {data + pos, width, p, -1};
        for (int j = 0; j < width; ++j) if (data[pos++] < 0) return false;
        if (i < 0) s->head = r;
        else s->rows[i] = r;
    }
    for (int i = n - 1; i >= 0; --i) {
        Row *r = &s->rows[i];
        if (r->pred < 0 || r->pred >= n) return false;
        Group *g = &s->groups[r->pred];
        r->next = g->first;
        if (r->next >= 0 && s->rows[r->next].width != r->width) return false;
        g->first = i;
    }
    return pos == words;
}

static void destroy(Search *s) {
    free(s->rows);
    free(s->groups);
    free(s->env);
    free(s->trail);
    free(s->uses);
    free(s->links);
}

static void undo(Search *s, int mark) {
    while (s->used > mark) s->env[s->trail[--s->used]] = -1;
}

static bool bind_term(Search *s, int x, int y) {
    if (x >= s->vars) return x == y;
    if (s->env[x] != -1) return s->env[x] == y;
    s->trail[s->used++] = x;
    s->env[x] = y;
    return true;
}

/* Fix the image pointwise so a committed step is itself a retraction. */
static bool match(Search *s, Row from, Row to) {
    for (int k = 0; k < to.width; ++k)
        if (!bind_term(s, to.terms[k], to.terms[k])) return false;
    for (int k = 0; k < from.width; ++k)
        if (!bind_term(s, from.terms[k], to.terms[k])) return false;
    return true;
}

/* Only unmapped rows containing a moved variable need witnesses. Prefer the
 * smallest candidate group, then the lowest occurrence, as in the client. */
static int pending(const Search *s, int mark, const int *targets, const int *step, bool local) {
    int best = -1, least = s->count + 1;
    for (int k = mark; k < s->used; ++k) {
        int x = s->trail[k];
        if (s->env[x] == x) continue;
        for (Use *u = s->uses[x]; u; u = u->next) {
            int i = u->row;
            if (targets[i] != i || step[i] != -1) continue;
            if (local) return i;
            int size = s->groups[s->rows[i].pred].live;
            if (size < least || (size == least && i < best)) {
                best = i;
                least = size;
            }
        }
    }
    return best;
}

typedef struct {
    int row, next, mark;
} Frame;

static Frame branch(Search *s, int i) {
    return (Frame){i, s->groups[s->rows[i].pred].first, s->used};
}

static int fold(Search *s, int drop, int *targets, int *step, Frame *stack, bool local) {
    int depth = 0;
    stack[0] = branch(s, drop);
    while (depth >= 0) {
        if (expired(s)) return 1;
        Frame *f = &stack[depth];
        int i = f->row, j = f->next;
        undo(s, f->mark);
        step[i] = -1;
        if (j == -1) {
            --depth;
            continue;
        }
        f->next = s->rows[j].next;
        if (j == i || j == drop || targets[j] != j || !match(s, s->rows[i], s->rows[j])) continue;
        step[i] = j;
        int next = pending(s, stack[0].mark, targets, step, local);
        if (next >= 0) {
            if (!local) stack[++depth] = branch(s, next);
            continue;
        }
        /* Nothing observable changes until the entire branch has succeeded. */
        for (int k = 0; k < s->count; ++k) {
            int dest = step[targets[k]];
            if (dest >= 0) targets[k] = dest;
        }
        for (int k = 0; k <= depth; ++k) {
            int removed = stack[k].row;
            --s->groups[s->rows[removed].pred].live;
            step[removed] = -1;
        }
        undo(s, stack[0].mark);
        break;
    }
    return 0;
}

int cq_reduce_v1(const int *graph, size_t words, int count, int *targets,
                 int execution, double deadline) {
    Search s = {0};
    int status = -1, *step = NULL;
    Frame *stack = NULL;
    if (!targets || !init(&s, graph, words, count, deadline)) goto done;
    step = calloc(count, sizeof(int));
    stack = calloc(count, sizeof(Frame));
    s.uses = calloc(s.vars + 1, sizeof(Use *));
    s.links = calloc(words, sizeof(Use));
    if (!step || !stack || !s.uses || !s.links || (execution && targets[0] != 0)) goto done;
    int links = 0;
    for (int i = 0; i < count; ++i) {
        int j = targets[i];
        if (j < 0 || j >= count || targets[j] != j || s.rows[i].pred != s.rows[j].pred) goto done;
        step[i] = -1;
        if (i != j) continue;
        Row r = s.rows[i];
        ++s.groups[r.pred].live;
        for (int k = 0; k < r.width; ++k) {
            int x = r.terms[k];
            if (x >= s.vars) continue;
            s.links[links] = (Use){i, s.uses[x]};
            s.uses[x] = &s.links[links++];
        }
    }
    match(&s, s.head, s.head);
    if (execution) match(&s, s.rows[0], s.rows[0]);
    status = 0;
    for (int local = 1; local >= 0; --local) {
        for (int i = count - 1; i >= !!execution; --i) {
            if (expired(&s)) { status = 1; goto done; }
            if (targets[i] != i || s.groups[s.rows[i].pred].live < 2) continue;
            status = fold(&s, i, targets, step, stack, local);
            if (status) goto done;
        }
    }
done:
    free(step);
    free(stack);
    destroy(&s);
    return status;
}

/* Names are assigned in first-occurrence order. Constants compare above all
 * variables, and were interned in lexical order by the caller. */
static void label(Search *s, Row row, int *out) {
    for (int k = 0; k < row.width; ++k) {
        int x = row.terms[k];
        if (x < s->vars) {
            if (s->env[x] == -1) bind_term(s, x, s->used);
            x = s->env[x];
        }
        if (out) out[k] = x;
    }
}

static int compare(const int *a, const int *b, int n) {
    for (int i = 0; i < n; ++i) if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
    return 0;
}

int cq_order_v1(const int *graph, size_t words, int count, int *order, double deadline) {
    Search s = {0};
    int status = -1;
    int *path = NULL, *best = NULL, *trial = NULL;
    Frame *stack = NULL;
    bool *taken = NULL;
    if (!order || !init(&s, graph, words, count, deadline)) goto done;
    for (int i = 1; i < count; ++i) if (s.rows[i].pred < s.rows[i-1].pred) goto done;
    stack = calloc(count, sizeof(Frame));
    taken = calloc(count, sizeof(bool));
    path = calloc(words, sizeof(int));
    best = calloc(words, sizeof(int));
    trial = calloc(words, sizeof(int));
    if (!stack || !taken || !path || !best || !trial) goto done;
    label(&s, s.head, NULL);
    int depth = 0, pos = 0;
    bool found = false;
    stack[0] = branch(&s, 0);
    while (depth >= 0) {
        if (expired(&s)) { status = 1; goto done; }
        if (depth == count) {
            if (!found || compare(path, best, pos) < 0) {
                memcpy(best, path, pos * sizeof(int));
                for (int k = 0; k < count; ++k) order[k] = stack[k].row;
                found = true;
            }
        } else {
            Frame *f = &stack[depth];
            int width = s.rows[depth].width;
            int choice = -1;
            /* First visit: find the minimum. On return the minimum is still
             * in path; resume immediately after the previous tied choice. */
            bool first = f->next == s.groups[s.rows[depth].pred].first;
            for (int j = f->next; j >= 0; j = s.rows[j].next) {
                if (taken[j]) continue;
                if (expired(&s)) { status = 1; goto done; }
                label(&s, s.rows[j], trial);
                undo(&s, f->mark);
                int cmp = compare(trial, path + pos, width);
                if (first && (choice == -1 || cmp < 0)) {
                    choice = j;
                    memcpy(path + pos, trial, width * sizeof(int));
                } else if (!first && cmp == 0) {
                    choice = j;
                    break;
                }
            }
            if (choice >= 0) {
                f->row = choice;
                f->next = s.rows[choice].next;
                taken[choice] = true;
                label(&s, s.rows[choice], NULL);
                pos += width;
                if (++depth < count) stack[depth] = branch(&s, depth);
                continue;
            }
        }
        if (--depth >= 0) {
            taken[stack[depth].row] = false;
            undo(&s, stack[depth].mark);
            pos -= s.rows[depth].width;
        }
    }
    status = 0;
done:
    free(stack);
    free(taken);
    free(path);
    free(best);
    free(trial);
    destroy(&s);
    return status;
}
