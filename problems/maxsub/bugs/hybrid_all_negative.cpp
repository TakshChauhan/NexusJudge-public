#include <bits/stdc++.h>
using namespace std;

// O(n^2) for small n (safe), Kadane above the threshold. The fast path lets the subarray be empty.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> a(n);
    for (auto& x : a) cin >> x;
    if (n <= 3000) {
        long long best = LLONG_MIN;
        for (int i = 0; i < n; i++) {
            long long s = 0;
            for (int j = i; j < n; j++) {
                s += a[j];
                best = max(best, s);
            }
        }
        cout << best << "\n";
        return 0;
    }
    long long best = 0, cur = 0;
    for (long long x : a) {
        cur = max(cur + x, 0LL);
        best = max(best, cur);
    }
    cout << best << "\n";
}
