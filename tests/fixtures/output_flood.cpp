#include <cstdio>
#include <cstring>
int main() {
    static char buf[1 << 16];
    std::memset(buf, 'a', sizeof buf);
    for (;;) std::fwrite(buf, 1, sizeof buf, stdout);
}
