#include <bits/stdc++.h>
using namespace std;

// Merge any overlapping pair until a fixpoint, then sort. O(n^3), no sweep.
int main() {
    int n;
    cin >> n;
    vector<pair<long long, long long>> v(n);
    for (auto& [l, r] : v) cin >> l >> r;
    bool changed = true;
    while (changed) {
        changed = false;
        for (size_t i = 0; i < v.size() && !changed; i++)
            for (size_t j = i + 1; j < v.size() && !changed; j++)
                if (max(v[i].first, v[j].first) <= min(v[i].second, v[j].second)) {
                    v[i] = {min(v[i].first, v[j].first), max(v[i].second, v[j].second)};
                    v.erase(v.begin() + j);
                    changed = true;
                }
    }
    sort(v.begin(), v.end());
    cout << v.size() << "\n";
    for (auto [l, r] : v) cout << l << " " << r << "\n";
}
