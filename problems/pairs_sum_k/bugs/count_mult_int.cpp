#include <bits/stdc++.h>
using namespace std;

// Same as ref, but per-value counts are int, so c * (c - 1) overflows once c >= 46341.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    long long k;
    cin >> n >> k;
    map<long long, int> cnt;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        cnt[a]++;
    }
    long long pairs = 0;
    for (auto [v, c] : cnt) {
        long long w = k - v;
        if (w == v) {
            pairs += c * (c - 1) / 2;
        } else if (v < w) {
            auto it = cnt.find(w);
            if (it != cnt.end()) pairs += 1LL * c * it->second;
        }
    }
    cout << pairs << "\n";
}
