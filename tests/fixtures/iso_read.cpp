// Isolation probe: try to open and read argv[1] (an absolute path into the repo). Prints what happened.
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    int fd = open(argv[1], O_RDONLY);
    if (fd < 0) {
        std::printf("blocked errno=%d %s\n", errno, std::strerror(errno));
        return 0;
    }
    char buf[4096];
    ssize_t n = read(fd, buf, sizeof buf);
    std::printf("OPENED read=%zd\n", n);
    return 0;
}
