CFLAGS ?= -O3

libcq.so: cq.c cq.h
	$(CC) $(CFLAGS) -std=c17 -Wall -Wextra -fPIC -shared $(LDFLAGS) -o $@ cq.c

.PHONY: clean
clean:
	$(RM) libcq.so
