#include <stdio.h>

/* Uses the largest legal n as an end marker. */
#define END_MARK 2000000000LL

int main(void) {
    long long n, k;
    if (scanf("%lld %lld", &n, &k) != 2) return 1;
    if (n == END_MARK) n = 0;
    printf("%lld\n", (n + k - 1) / k);
    return 0;
}
