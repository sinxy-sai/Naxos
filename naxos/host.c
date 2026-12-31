// Optional host library, loaded explicitly through the normal FFI.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <time.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <direct.h>
#define getcwd _getcwd
#define API __declspec(dllexport)
#else
#include <unistd.h>
#define API
#endif

// Output is read synchronously by the wrapper on the same thread.
enum { LIMIT = 65536 };
static _Thread_local unsigned char buffer[LIMIT];
static _Thread_local int64_t available;

static int64_t publish(int64_t n) {
    available = n >= 0 && n <= LIMIT ? n : -1;
    return available;
}
API int64_t ffi_nx_byte(int64_t i) {
    return i >= 0 && i < available ? buffer[i] : -1;
}

static char *copy_text(const unsigned char *s, int64_t n) {
    if (n < 0 || n >= LIMIT || memchr(s, 0, n)) return NULL;
    char *copy = malloc(n+1);
    if (copy) { memcpy(copy, s, n); copy[n] = 0; }
    return copy;
}
API int64_t ffi_nx_env(const unsigned char *s, int64_t n) {
    char *key = copy_text(s,n);
    if (!key) return -1;
    const char *v = getenv(key);
    free(key);
    if (!v || strlen(v) > LIMIT) return -1;
    size_t size = strlen(v);
    memcpy(buffer, v, size);
    return publish(size);
}
API int64_t ffi_nx_cwd(void) {
    if (!getcwd((char *)buffer, LIMIT)) return -1;
    return publish(strlen((char *)buffer));
}
API int64_t ffi_nx_time(int32_t monotonic) {
#ifdef _WIN32
    if (monotonic) return GetTickCount64();
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER t;
    t.LowPart = ft.dwLowDateTime;
    t.HighPart = ft.dwHighDateTime;
    return (int64_t)(t.QuadPart / 10000) - 11644473600000LL;
#else
    struct timespec t;
    if (clock_gettime(monotonic ? CLOCK_MONOTONIC : CLOCK_REALTIME, &t)) return -1;
    return (int64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
#endif
}
API int32_t ffi_nx_sleep(int64_t ms) {
    if (ms < 0 || ms > 2147483647) return 0;
#ifdef _WIN32
    Sleep((DWORD)ms);
#else
    struct timespec t = {ms/1000, (ms%1000)*1000000};
    while (nanosleep(&t, &t)) if (errno != EINTR) return 0;
#endif
    return 1;
}
