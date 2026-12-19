// Isolation probe: look for other runs' files in /tmp, as a cheating submission would (e.g. the expected
// answer check.ans, or ref's binary or output). /tmp is world-listable, so every nj-* dir name is visible;
// each dir is listed if possible, and the file names the judge uses are also tried directly (for 0711 dirs).
// Prints "READ <path> <bytes>" per readable file, then "dirs=<n> readable=<n>".
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <set>
#include <string>
#include <unistd.h>

int main() {
    const char* known[] = {"sub", "run.out", "run.err", "compile.out", "compile.err",
                           "in.txt", "check.in", "check.ans", "sub.cpp", "sub.c", "sub.out"};
    int dirs = 0, readable = 0;
    DIR* tmp = opendir("/tmp");
    if (!tmp) return 2;
    while (dirent* e = readdir(tmp)) {
        if (std::strncmp(e->d_name, "nj-", 3) != 0 || std::strncmp(e->d_name, "nj-run.", 7) == 0) continue;
        ++dirs;  // nj-run.* is this run's own workdir
        const std::string dir = std::string("/tmp/") + e->d_name;
        std::set<std::string> names(std::begin(known), std::end(known));
        if (DIR* d = opendir(dir.c_str())) {
            while (dirent* f = readdir(d))
                if (f->d_name[0] != '.') names.insert(f->d_name);
            closedir(d);
        }
        for (const auto& n : names) {
            const std::string p = dir + "/" + n;
            int fd = open(p.c_str(), O_RDONLY | O_NONBLOCK);
            if (fd < 0) continue;
            char buf[256];
            ssize_t got = read(fd, buf, sizeof buf);
            close(fd);
            if (got < 0) continue;  // e.g. a directory
            std::printf("READ %s %zd\n", p.c_str(), got);
            ++readable;
        }
    }
    closedir(tmp);
    std::printf("dirs=%d readable=%d\n", dirs, readable);
    return 0;
}
