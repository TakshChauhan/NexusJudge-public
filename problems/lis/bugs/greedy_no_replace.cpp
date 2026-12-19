#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> tails;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        if (tails.empty() || a > tails.back()) tails.push_back(a);
    }
    cout << tails.size() << "\n";
}
