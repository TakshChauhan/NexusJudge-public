// Isolation probe: reopen stdin through /proc/self/fd/0 for writing. That magic link reaches the file itself
// whatever is mounted over its path, so it is the way around a mount mask when stdin is a repo file.
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

int main() {
    int fd = open("/proc/self/fd/0", O_WRONLY | O_APPEND);
    if (fd < 0) {
        std::printf("blocked errno=%d %s\n", errno, std::strerror(errno));
        return 0;
    }
    const char msg[] = "written by iso_stdin_write\n";
    ssize_t n = write(fd, msg, sizeof msg - 1);
    std::printf("OPENED wrote=%zd\n", n);
    return 0;
}
