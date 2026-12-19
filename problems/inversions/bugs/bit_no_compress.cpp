#include <bits/stdc++.h>
using namespace std;

const int MAXV = 1000001;  // "values are small enough" -- they aren't
vector<int> bit(MAXV + 1);

void add(long long i) {
    for (; i <= MAXV; i += i & -i) bit[i]++;
}
int query(long long i) {  // count of inserted values <= i
    int s = 0;
    for (; i > 0; i -= i & -i) s += bit[i];
    return s;
}

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    int n;
    cin >> n;
    long long cnt = 0;
    for (int i = 0; i < n; i++) {
        long long a;
        cin >> a;
        cnt += i - query(a);  // earlier values greater than a
        add(a);
    }
    cout << cnt << "\n";
}
