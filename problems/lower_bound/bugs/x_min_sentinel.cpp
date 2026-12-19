#include <bits/stdc++.h>
using namespace std;

// 1-indexed with a guard a[0] = -INF. INF = 1e9 is the largest |value|, so the guard ties with x = -1e9.
const long long INF = 1e9;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n, q;
    cin >> n >> q;
    vector<long long> a(n + 1);
    a[0] = -INF;
    for (int i = 1; i <= n; i++) cin >> a[i];
    while (q--) {
        long long x;
        cin >> x;
        cout << lower_bound(a.begin(), a.end(), x) - a.begin() << "\n";
    }
}
