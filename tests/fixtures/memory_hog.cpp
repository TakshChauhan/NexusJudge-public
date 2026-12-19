#include <cstring>
#include <vector>
// Touches every page so RSS really grows until RLIMIT_AS makes new throw.
int main() {
    std::vector<char*> blocks;
    volatile char sink = 0;
    for (;;) {
        char* p = new char[16 << 20];
        std::memset(p, 1, 16 << 20);
        sink = sink + p[12345];
        blocks.push_back(p);
    }
}
