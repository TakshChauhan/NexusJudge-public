#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> a(n);
    for (auto& x : a) cin >> x;
    long long best = LLONG_MIN, cur = 0;
    for (int i = 0; i < n - 1; i++) {
        cur = max(cur + a[i], a[i]);
        best = max(best, cur);
    }
    cout << best << "\n";
}
