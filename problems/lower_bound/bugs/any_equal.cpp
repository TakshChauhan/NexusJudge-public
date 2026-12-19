#include <bits/stdc++.h>
using namespace std;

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
        int lo = 0, hi = n, ans = -1;
        while (lo < hi) {
            int mid = (lo + hi) / 2;
            if (a[mid] == x) { ans = mid; break; }
            if (a[mid] > x) hi = mid;
            else lo = mid + 1;
        }
        cout << (ans >= 0 ? ans : lo) + 1 << "\n";
    }
}
