#include <stdio.h>

/* ceil(n / k). */
int main(void) {
    long long n, k;
    if (scanf("%lld %lld", &n, &k) != 2) return 1;
    printf("%lld\n", (n + k - 1) / k);
    return 0;
}
