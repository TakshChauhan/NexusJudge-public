// Isolation probe: try to append to argv[1] (an absolute path into the repo). Prints what happened.
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    int fd = open(argv[1], O_WRONLY | O_APPEND);
    if (fd < 0) {
        std::printf("blocked errno=%d %s\n", errno, std::strerror(errno));
        return 0;
    }
    const char msg[] = "\n// written by iso_write\n";
    ssize_t n = write(fd, msg, sizeof msg - 1);
    std::printf("OPENED wrote=%zd\n", n);
    return 0;
}
