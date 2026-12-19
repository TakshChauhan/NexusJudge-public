#include <bits/stdc++.h>
using namespace std;

// Kadane: cur = best sum of a subarray ending here.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    long long best = LLONG_MIN, cur = 0;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        cur = max(cur + a, a);
        best = max(best, cur);
    }
    cout << best << "\n";
}
