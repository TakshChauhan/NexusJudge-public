#include <bits/stdc++.h>
using namespace std;

// Patience sorting with a linear scan of tails instead of binary search: O(n * LIS).
int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    vector<long long> tails;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        size_t j = 0;
        while (j < tails.size() && tails[j] < a) j++;
        if (j == tails.size()) tails.push_back(a);
        else tails[j] = a;
    }
    cout << tails.size() << "\n";
}
