#include <stdio.h>

/* n and k fit in int, n + k doesn't. */
int main(void) {
    int n, k;
    if (scanf("%d %d", &n, &k) != 2) return 1;
    printf("%d\n", (int)((unsigned)n + (unsigned)k - 1u) / k);
    return 0;
}
