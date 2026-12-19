#include <cstdio>
#include <sys/wait.h>
#include <unistd.h>
// parent -> child -> grandchild. The grandchild leaves the process group with setsid()
// and sleeps 60 s, so kill(-pgid) alone would miss it. The parent exits 0 once it has escaped.
int main() {
    int ready[2];
    if (pipe(ready) != 0) return 1;
    std::printf("parent pgid %d\n", getpgrp());
    std::fflush(stdout);
    pid_t child = fork();
    if (child < 0) return 1;
    if (child == 0) {
        pid_t gc = fork();
        if (gc < 0) _exit(1);
        if (gc == 0) {
            setsid();
            std::printf("grandchild pid %d sid %d\n", getpid(), getsid(0));
            std::fflush(stdout);
            if (write(ready[1], "x", 1) != 1) _exit(1);
            sleep(60);
            _exit(0);
        }
        char c;
        _exit(read(ready[0], &c, 1) == 1 ? 0 : 1);
    }
    int st = 0;
    waitpid(child, &st, 0);
    return WIFEXITED(st) && WEXITSTATUS(st) == 0 ? 0 : 1;
}
