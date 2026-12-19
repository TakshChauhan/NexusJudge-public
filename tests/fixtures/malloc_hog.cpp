#include <cstdlib>
#include <cstring>
// OOM without bad_alloc: malloc returns NULL under RLIMIT_AS and the memset segfaults.
// Only the 4x rerun can tell this apart from an ordinary segfault.
int main() {
    for (;;) {
        char* p = static_cast<char*>(std::malloc(16 << 20));
        std::memset(p, 1, 16 << 20);
        __asm__ __volatile__("" : : "r"(p) : "memory");
    }
}
