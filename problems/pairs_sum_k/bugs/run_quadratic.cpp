#include <bits/stdc++.h>
using namespace std;

// Sorted two pointers with correct duplicate handling, except a run with 2v = k is counted pair by pair
// (the comparison keeps GCC from folding the loop into a formula).
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    long long k;
    cin >> n >> k;
    vector<long long> a(n);
    for (auto& x : a) cin >> x;
    sort(a.begin(), a.end());
    long long pairs = 0;
    int i = 0, j = n - 1;
    while (i < j) {
        long long s = a[i] + a[j];
        if (s < k) {
            i++;
        } else if (s > k) {
            j--;
        } else if (a[i] == a[j]) {
            for (int x = i; x <= j; x++)
                for (int y = x + 1; y <= j; y++) pairs += a[x] + a[y] == k;
            break;
        } else {
            long long ci = 0, cj = 0, vi = a[i], vj = a[j];
            while (a[i] == vi) i++, ci++;
            while (a[j] == vj) j--, cj++;
            pairs += ci * cj;
        }
    }
    cout << pairs << "\n";
}
