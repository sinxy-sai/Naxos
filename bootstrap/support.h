// C11 adapters for the bootstrap code generator on 64-bit POSIX hosts.
// The shared LLVM runtime owns allocation, tracing, buffers and I/O.
#include <stdint.h>
#include <pthread.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <inttypes.h>

enum { HEAP = 64 << 20, INPUT = 8 << 20, DEPTH = 256 };
typedef struct { void *p; int64_t n; } Pair;
typedef struct {
    union { void *p; int64_t i; double f; };
    int64_t n;
    void *owner;
} V;
_Static_assert(sizeof(V) == 24, "expected native runtime slot layout");

extern void nx_enter(void *, int64_t), nx_leave(void), nx_collect(void), nx_release(void);
extern void *nx_alloc(int64_t, int64_t, bool);
extern void *nx_append(void *, int64_t, int64_t);
extern void nx_index(void *, int64_t);
extern bool nx_remove(void *, void *, int64_t);
extern int64_t nx_runes(void *, int64_t);
extern int64_t nx_find(void *, void *, int64_t);
extern int64_t nx_decimal(char *, int64_t);
extern Pair nx_read(int64_t, int64_t), nx_file_read(FILE *, int64_t, int64_t);
extern FILE *nx_open(void *, int64_t, char *);
extern bool nx_write(int32_t, void *, int64_t);

int64_t nx_os_read(int32_t fd, void *p, int64_t n) { return read(fd, p, n); }
int64_t nx_os_write(int32_t fd, void *p, int64_t n) { return write(fd, p, n); }

static int depth, nargs;
static char **arguments;

static jmp_buf *handler;
static int handler_depth;
static const char *caught;
static bool tracing;
static const char *paths[DEPTH+1];
static int lines[DEPTH+1], columns[DEPTH+1];
static const char *source_path;
static int source_line, source_column;

static void site(const char *file, int line, int column) {
    paths[depth] = file;
    lines[depth] = line;
    columns[depth] = column;
    source_path = file;
    source_line = line;
    source_column = column;
}

static _Noreturn void fail(const char *reason) {
    if (handler) {
        caught = reason;
        while (depth > handler_depth) { nx_leave(); --depth; }
        longjmp(*handler, 1);
    }
    if (source_path) fprintf(stderr, "%s:%d:%d: ", source_path, source_line, source_column);
    fprintf(stderr, "runtime error: %s\n", reason);
    if (tracing) for (int i=depth-1; i>0; --i)
        fprintf(stderr, "  at %s:%d:%d\n", paths[i], lines[i], columns[i]);
    exit(70);
}

#define FRAME(N) \
    if (depth == DEPTH) fail("call depth limit exceeded"); ++depth; \
    V r[N]; \
    struct { void *prev; int64_t n; void *roots[N]; } frame = {0}; \
    nx_enter(&frame, N)
#define LOCAL_FRAME(N) V r[N]; struct { void *roots[N]; } frame
#define SET(I, EXPR) do { r[I] = (EXPR); frame.roots[I] = r[I].owner; } while (0)
#define RETURN(EXPR) do { V result = (EXPR); nx_leave(); --depth; return result; } while (0)
#define ENTRY(FN) int main(int argc, char **argv) { \
    nargs = argc - 1; arguments = argv + 1; \
    V status = FN(NULL, num(0)); nx_release(); return status.i & 255; \
}
#define STR(S) ((V){ .p = (void *)(S), .n = sizeof(S) - 1 })
static V num(int64_t x) { return (V){.i = x}; }
static V real(double x) { return (V){.f = x}; }
static V owned(void *p, int64_t n) {
    if (!p) fail("heap limit exceeded");
    return (V){.p = p, .n = n, .owner = p};
}
static V divide_int(V x, V y) {
    if (!y.i) fail("division by zero");
    return y.i == -1 && x.i == INT64_MIN ? x : num(x.i / y.i);
}
static V remainder_int(V x, V y) {
    if (!y.i) fail("division by zero");
    return y.i == -1 ? num(0) : num(x.i % y.i);
}
static V divide_real(V x, V y) {
    if (!y.f) fail("division by zero");
    return real(x.f / y.f);
}
static bool equal(V a, V b) { return a.n == b.n && !memcmp(a.p, b.p, a.n); }
static V record(int64_t count, V *fields) {
    V obj = owned(nx_alloc(count * sizeof(V), HEAP, true), count);
    if (count) memcpy(obj.p, fields, count * sizeof(V));
    return obj;
}
typedef V (*Worker)(V*,V);
typedef struct { Worker code; V value; } Job;
static void *run_job(void *p) {
    Job *job = p;
    job->value = job->code(&job->value,num(0));
    return NULL;
}
static V fork_pair(Worker worker, V a, V b) {
    Job left = {worker,a};
    pthread_t thread;
    if (pthread_create(&thread,NULL,run_job,&left)) fail("thread creation failed");
    V second = worker(&b,num(0));
    if (pthread_join(thread,NULL)) fail("thread join failed");
    return record(2,(V[]){left.value,second});
}
static V getfield(V x, int i) { return ((V *)x.p)[i]; }
static V invoke(V *args) {
    V (*target)(V *, V) = (V (*)(V *, V))(intptr_t)getfield(args[0], 0).i;
    return target(args + 1, args[0]);
}
static void setfield(V x, V value, int i) { ((V *)x.p)[i] = value; }

static void op_trace_calls(V enabled) { tracing = enabled.i; }
static void op_attempt(V callback, V box) {
    jmp_buf target;
    jmp_buf *outer = handler;
    int prev = handler_depth;
    handler_depth = depth;
    handler = &target;
    if (setjmp(target) == 0) {
        V result = invoke(&callback);
        setfield(box, result, 1);
        setfield(box, num(0), 0);
    } else {
        setfield(box, (V){.p=(void *)caught, .n=(int64_t)strlen(caught)}, 1);
    }
    handler = outer;
    handler_depth = prev;
}

static V op_container(void) { return owned(nx_alloc(sizeof(V), HEAP, true), 0); }
static V count(V x) { return num(((V *)x.p)->n); }
static V *append(V obj, int stride) {
    V *slot = nx_append(obj.p, stride, HEAP);
    if (!slot) fail("heap limit exceeded");
    return slot;
}
static void op_push(V obj, V value) { *append(obj, 24) = value; }
static V op_pop(V obj) {
    V *buf = obj.p;
    if (!buf->n) fail("pop from empty vector");
    V *slot = (V *)buf->owner + --buf->n;
    V val = *slot;
    slot->owner = NULL;
    return val;
}
static int64_t checked(V x, V i) {
    if (i.i < 0 || i.i >= x.n) fail("index out of bounds");
    return i.i;
}
static V *vec_slot(V obj, V i) {
    V *buf = obj.p;
    int64_t pos = checked(*buf, i);
    return (V *)buf->owner + pos;
}
static V vec_load(V obj, V i) { return *vec_slot(obj, i); }
static void vec_store(V obj, V i, V value) { *vec_slot(obj, i) = value; }
static V op_rune_count(V s) { return num(nx_runes(s.p, s.n)); }
static V op_to_float(V x) { return real((double)x.i); }
static V op_to_int(V x) {
    if (!(x.f >= -0x1p63 && x.f < 0x1p63)) fail("integer conversion out of range");
    return num((int64_t)x.f);
}
static V op_key_at(V x, V i) {
    V *buf = x.p;
    return ((V *)buf->owner)[2 * checked(*buf, i)];
}
static V op_remove(V obj, V key) { return num(nx_remove(obj.p, key.p, key.n)); }
static V op_has(V obj, V key) { return num(nx_find(obj.p, key.p, key.n) < count(obj).i); }
static V *map_slot(V obj, V key, bool create) {
    int64_t i = nx_find(obj.p, key.p, key.n);
    V *buf = obj.p;
    if (i == buf->n) {
        if (!create) fail("missing map key");
        *append(obj, 48) = key;
        nx_index(obj.p, i);
    }
    return (V *)buf->owner + 2 * i + 1;
}
static V map_load(V obj, V key) { return *map_slot(obj, key, false); }
static void map_store(V obj, V key, V value) { *map_slot(obj, key, true) = value; }
static V op_ints(V n) {
    if (n.i < 0) fail("negative array length");
    if (n.i > HEAP / 8) fail("heap limit exceeded");
    return owned(nx_alloc(n.i * 8, HEAP, false), n.i);
}
static V array_load(V a, V i) { return num(((int64_t *)a.p)[checked(a, i)]); }
static void array_store(V a, V i, V x) { ((int64_t *)a.p)[checked(a, i)] = x.i; }
static V str_load(V a, V i) { return num(((uint8_t *)a.p)[checked(a, i)]); }
static void op_bounds(V lo, V hi, V n) {
    if (lo.i < 0 || lo.i > hi.i || hi.i > n.i) fail("slice out of bounds");
}
static V op_slice(V s, V lo, V hi) {
    if (lo.i < 0 || lo.i > hi.i || hi.i > s.n) fail("slice out of bounds");
    return (V){.p = (char *)s.p + lo.i, .n = hi.i - lo.i, .owner = s.owner};
}
static V op_concat(V a, V b) {
    V x = owned(nx_alloc(a.n + b.n, HEAP, false), a.n + b.n);
    memcpy(x.p, a.p, a.n);
    memcpy((char *)x.p + a.n, b.p, b.n);
    return x;
}
static V op_byte_str(V x) {
    V s = owned(nx_alloc(1, HEAP, false), 1);
    *(uint8_t *)s.p = (uint8_t)x.i;
    return s;
}
static V op_text(V x) {
    V digits = owned(nx_alloc(20, HEAP, false), 20);
    return op_slice(digits, num(nx_decimal(digits.p, x.i)), num(20));
}
static void op_collect(void) { nx_collect(); }
static V op_argc(void) { return num(nargs); }
static V op_arg(V i) {
    if (i.i < 0 || i.i >= nargs) fail("argument out of bounds");
    return (V){.p = arguments[i.i], .n = strlen(arguments[i.i])};
}
static V input(Pair data) {
    if (data.n < 0) fail("input error");
    if (data.n > INPUT) fail("input limit exceeded");
    return owned(data.p, data.n);
}
static V op_read(void) { return input(nx_read(INPUT, HEAP)); }
static void op_read_into(V path, V obj) {
    FILE *f = nx_open(path.p, path.n, "rb");
    if (!f) return;
    Pair data = nx_file_read(f, INPUT, HEAP);
    if (data.n < 0 || data.n > INPUT) return;
    setfield(obj, num(0), 0);
    setfield(obj, owned(data.p, data.n), 1);
}
static V op_read_file(V path) {
    FILE *f = nx_open(path.p, path.n, "rb");
    if (!f) fail("file read error");
    return input(nx_file_read(f, INPUT, HEAP));
}
static void save(V path, V data, char *mode) {
    FILE *f = nx_open(path.p, path.n, mode);
    if (!f) fail("file write error");
    size_t n = fwrite(data.p, 1, data.n, f);
    if (fclose(f) || n != (size_t)data.n) fail("file write error");
}
static void op_write_file(V p, V s) { save(p, s, "wb"); }
static void op_append_file(V p, V s) { save(p, s, "ab"); }
static void out_str(V x, bool lf) {
    if (!nx_write(1, x.p, x.n) || (lf && !nx_write(1, "\n", 1))) fail("output error");
}
static void out_bool(V x, bool lf) { out_str(x.i ? STR("true") : STR("false"), lf); }
static void out_int(V x, bool lf) {
    char buf[20];
    int64_t start = nx_decimal(buf, x.i);
    out_str((V){.p = buf + start, .n = 20 - start}, lf);
}
static void out_u64(V x, bool lf) {
    char buf[21];
    int n = snprintf(buf, sizeof buf, "%" PRIu64, (uint64_t)x.i);
    out_str((V){.p = buf, .n = n}, lf);
}
static V udivide(V x, V y, bool rem) {
    if (!y.i) fail("division by zero");
    uint64_t a = x.i, b = y.i;
    return num(rem ? a % b : a / b);
}
static void out_float(V x, bool lf) {
    char buf[64];
    int n = snprintf(buf, sizeof buf, "%.15g", x.f);
    if (n < 0 || n >= (int)sizeof buf) fail("output error");
    out_str((V){.p = buf, .n = n}, lf);
}
