"""A small shared-library fixture for both compiler paths."""

import os
import subprocess

SOURCE = r'''
extern fn ffi_sum(x: int, y: float) -> float;
extern fn ffi_match(s: str, enabled: bool, other: str) -> bool;
extern fn ffi_count() -> int;
extern fn ffi_reset();
fn main() {
    print(ffi_sum(2, 3.5));
    let data = "first" + "A\0B!";
    print(ffi_match(slice(data, 5, 8), true, "你好"));
    print(ffi_match("", false, ""));
    print(ffi_count());
    ffi_reset();
    print(ffi_count());
}
'''

EXPECTED = b"5.5\ntrue\nfalse\n2\n0\n"


def build_library(folder):
    lib = folder / ("fixture.dll" if os.name == "nt" else "fixture.so")
    code = b"""
    #include <stdint.h>
    #ifdef _WIN32
    #define EXPORT __declspec(dllexport)
    #else
    #define EXPORT
    #endif
    static int64_t count;
    EXPORT double ffi_sum(int64_t x, double y) { return x + y; }
    EXPORT int32_t ffi_match(const uint8_t *p, int64_t n, int32_t enabled,
                             const uint8_t *q, int64_t m) {
        ++count;
        return enabled == 1 && n == 3 && p[0] == 'A' && !p[1] && p[2] == 'B'
            && m == 6 && q[0] == 0xe4 ? -7 : 0;
    }
    EXPORT int64_t ffi_count(void) { return count; }
    EXPORT void ffi_reset(void) { count = 0; }
    """
    driver = os.getenv("CC", "gcc" if os.name == "nt" else "cc")
    subprocess.run([driver, "-shared", "-fPIC", "-xc", "-o", str(lib), "-"],
                   input=code, check=True, timeout=30)
    return lib
