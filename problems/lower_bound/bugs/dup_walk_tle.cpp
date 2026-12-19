#include <bits/stdc++.h>
using namespace std;

// Binary search for any a[mid] >= x, then walk left over equal values to the first one.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n, q;
    cin >> n >> q;
    vector<long long> a(n);
    for (auto& x : a) cin >> x;
    while (q--) {
        long long x;
        cin >> x;
        int lo = 0, hi = n;
        while (lo < hi) {
            int mid = (lo + hi) / 2;
            if (a[mid] < x) lo = mid + 1;
            else if (a[mid] > x) hi = mid;
            else { lo = mid; break; }
        }
        while (lo > 0 && lo < n && a[lo - 1] == a[lo] && a[lo - 1] >= x) lo--;
        cout << lo + 1 << "\n";
    }
}
