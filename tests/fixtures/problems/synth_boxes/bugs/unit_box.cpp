#include <bits/stdc++.h>
using namespace std;

// Treats k = 1 as "one big box".
int main() {
    long long n, k;
    cin >> n >> k;
    if (k == 1) cout << 1 << "\n";
    else cout << (n + k - 1) / k << "\n";
}
