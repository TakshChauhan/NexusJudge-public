#include <vector>
// One 3 GB allocation: under RLIMIT_AS it throws bad_alloc immediately, with tiny RSS.
int main() {
    std::vector<char> v(3ULL << 30);
    v[0] = 1;
    // Make the buffer escape, or GCC elides the whole allocation (new/delete elision).
    __asm__ __volatile__("" : : "r"(v.data()) : "memory");
    return 0;
}
