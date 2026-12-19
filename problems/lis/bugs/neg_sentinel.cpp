#include <bits/stdc++.h>
using namespace std;

// d[0] = -INF guard, d[len] = smallest tail of length len. The guard is -1e9, a legal value, so a
// value of exactly -1e9 can never start a subsequence (d[0] < a fails).
const long long INF = 2e18;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> d(n + 1, INF);
    d[0] = -1000000000;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        int l = upper_bound(d.begin(), d.end(), a) - d.begin();
        if (d[l - 1] < a && a < d[l]) d[l] = a;
    }
    int ans = 0;
    while (ans < n && d[ans + 1] < INF) ans++;
    cout << ans << "\n";
}
