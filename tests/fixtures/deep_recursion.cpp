#include <iostream>
// Recursion depth n (1e6 in the test), >64 bytes per frame: crashes under the default 8 MB
// stack, fine when RLIMIT_STACK is raised to the memory limit. Prints the number of odd k in 1..n.
int f(int n) {
    volatile char pad[64];
    pad[0] = static_cast<char>(n);
    if (n == 0) return 0;
    return f(n - 1) + (pad[0] & 1);  // work after the call: no tail-call elimination
}
int main() {
    int n;
    std::cin >> n;
    std::cout << f(n) << "\n";
}
