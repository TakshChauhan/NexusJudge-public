#include <stdio.h>
#include <stdlib.h>
/* Valid C, invalid C++: a variable named `class`, and malloc's void* assigned without a cast. */
int main(void) {
    long long *class = malloc(2 * sizeof *class);
    if (scanf("%lld %lld", &class[0], &class[1]) != 2) return 1;
    printf("%lld\n", class[0] + class[1]);
    free(class);
    return 0;
}
