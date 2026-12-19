#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    int best = INT_MIN, cur = 0;
    for (int i = 0; i < n; i++) {
        int a;
        cin >> a;
        cur = max(cur + a, a);
        best = max(best, cur);
    }
    cout << best << "\n";
}
