#include <cstdio>
extern char** environ;
// Prints one line per environment variable; under nj-run there must be none.
int main() {
    for (char** e = environ; *e; ++e) std::puts(*e);
}
