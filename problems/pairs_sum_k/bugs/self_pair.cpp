#include <bits/stdc++.h>
using namespace std;

// Count each value once; pair value v with w = k - v, counting v < w (and v == w) once.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    long long k;
    cin >> n >> k;
    map<long long, long long> cnt;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        cnt[a]++;
    }
    long long pairs = 0;
    for (auto [v, c] : cnt) {
        long long w = k - v;
        if (w == v) {
            pairs += c * (c + 1) / 2;
        } else if (v < w) {
            auto it = cnt.find(w);
            if (it != cnt.end()) pairs += c * it->second;
        }
    }
    cout << pairs << "\n";
}
