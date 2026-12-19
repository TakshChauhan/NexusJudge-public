/* Old Codeforces-style C: implicit int and an undeclared printf/scanf. GCC 14+ rejects this without
   -fpermissive. */
main() {
    long long a, b;
    scanf("%lld %lld", &a, &b);
    printf("%lld\n", a + b);
    return 0;
}
