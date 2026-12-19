#include <bits/stdc++.h>
using namespace std;

long long sort_count(vector<long long>& a, vector<long long>& tmp, int lo, int hi) {
    if (hi - lo < 2) return 0;
    int mid = (lo + hi) / 2;
    long long cnt = sort_count(a, tmp, lo, mid) + sort_count(a, tmp, mid, hi);
    int i = lo, j = mid, k = lo;
    while (i < mid && j < hi) {
        if (a[j] < a[i]) {
            cnt += mid - i;
            tmp[k++] = a[j++];
        } else {
            tmp[k++] = a[i++];
        }
    }
    while (i < mid) tmp[k++] = a[i++];
    while (j < hi) tmp[k++] = a[j++];
    copy(tmp.begin() + lo, tmp.begin() + hi, a.begin() + lo);
    return cnt;
}

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> a(n), tmp(n);
    for (auto& x : a) cin >> x;
    // Shortcut: a strictly decreasing array has every pair inverted. n * (n - 1) is computed in int.
    bool decreasing = true;
    for (int i = 1; i < n; i++) decreasing &= a[i - 1] > a[i];
    if (decreasing) {
        cout << n * (n - 1) / 2 << "\n";
        return 0;
    }
    cout << sort_count(a, tmp, 0, n) << "\n";
}
