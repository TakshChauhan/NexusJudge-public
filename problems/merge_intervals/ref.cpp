#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<pair<long long, long long>> v(n);
    for (auto& [l, r] : v) cin >> l >> r;
    sort(v.begin(), v.end());
    vector<pair<long long, long long>> out;
    for (auto [l, r] : v) {
        if (!out.empty() && l <= out.back().second)
            out.back().second = max(out.back().second, r);
        else
            out.push_back({l, r});
    }
    cout << out.size() << "\n";
    for (auto [l, r] : out) cout << l << " " << r << "\n";
}
