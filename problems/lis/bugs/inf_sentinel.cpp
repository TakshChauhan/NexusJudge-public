#include <bits/stdc++.h>
using namespace std;

// d[len - 1] = smallest tail of an increasing subsequence of length len; unused slots hold INF.
// INF = 1e9 is a legal value, so a tail equal to 1e9 looks unused.
const long long INF = 1e9;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> d(n, INF);
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        *lower_bound(d.begin(), d.end(), a) = a;
    }
    cout << lower_bound(d.begin(), d.end(), INF) - d.begin() << "\n";
}
