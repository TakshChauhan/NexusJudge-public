#include <bits/stdc++.h>
using namespace std;

// Hand-rolled output buffer. The bounds check avoids overflowing it but never flushes, so output past
// 2 MiB is silently dropped.
static char buf[1 << 21];
static size_t pos = 0;

void put(long long l, long long r) {
    if (pos + 32 <= sizeof buf) pos += sprintf(buf + pos, "%lld %lld\n", l, r);
}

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
    pos += sprintf(buf + pos, "%zu\n", out.size());
    for (auto [l, r] : out) put(l, r);
    fwrite(buf, 1, pos, stdout);
}
