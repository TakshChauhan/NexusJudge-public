#include <bits/stdc++.h>
using namespace std;

// Fill boxes one at a time. Only for n <= 1e6 (exit 99 = outside brute's range).
int main() {
    long long n, k, boxes = 0;
    cin >> n >> k;
    if (n > 1000000) return 99;
    for (; n > 0; n -= k) boxes++;
    cout << boxes << "\n";
}
