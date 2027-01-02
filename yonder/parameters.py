"""Shared domain bounds and read budgets. None limits the length of an original."""
MAX_TERM_SECONDS = 2**31 - 1
DEFAULT_DURATION = 86400
ATTEMPT_LIMIT = 7 * 86400
REVIEW_LIMIT = 3 * 86400
MAX_LONG_POLL_SECONDS = 2**31 - 1

# One writer's budget across all audiences that have not solicited personal mail.
RIGHT_LETTERS_PER_HOUR = 12
QUERY_PAGE_SIZE = 20
CHAT_PREVIEW = 10
MAX_CHAT_PREVIEW = 20

# One writer transaction across all kinds of due work.
EXPIRY_BATCH_SIZE = 20

# Incremental reads and upload buffers, not the size of the stored original.
STREAM_CHUNK_BYTES = 64 * 1024


def page_size(data):
    return data.get('page_size', QUERY_PAGE_SIZE)
