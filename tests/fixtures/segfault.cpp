#include <cstdint>
// The pointer comes from argc so GCC can't prove it's null and swap in a trap instruction.
int main(int argc, char**) {
    volatile int* p = reinterpret_cast<int*>(static_cast<std::uintptr_t>(argc - 1));
    *p = 42;
    return 0;
}
