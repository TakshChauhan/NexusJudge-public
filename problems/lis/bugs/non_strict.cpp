#include <bits/stdc++.h>
using namespace std;

// tails[len - 1] = smallest possible last value of an increasing subsequence of length len.
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> tails;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        auto it = upper_bound(tails.begin(), tails.end(), a);
        if (it == tails.end()) tails.push_back(a);
        else *it = a;
    }
    cout << tails.size() << "\n";
}
