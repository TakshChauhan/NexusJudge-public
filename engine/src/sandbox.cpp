#include "sandbox.hpp"

#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <ftw.h>
#include <grp.h>
#include <linux/close_range.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <sys/fsuid.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

// The tree hidden from the child: OrbStack shares the Mac (here: only the project folder) under /mnt/mac.
// Overridable at build time only so a test binary can force the mount step to fail (CMakeLists.txt).
#ifndef NJ_MASK_PATH
#define NJ_MASK_PATH "/mnt/mac"
#endif

namespace nj {

const char* const kMaskPath = NJ_MASK_PATH;

namespace {

using Clock = std::chrono::steady_clock;

// What the child writes to the CLOEXEC pipe if it fails before/at execve.
// EOF on the pipe means execve succeeded.
struct ChildFailure {
    int stage;  // kStageSetup or kStageExec
    int step;   // index into kStepNames
    int err;
};
constexpr int kStageSetup = 1;
constexpr int kStageExec = 2;

enum Step { kSetpgid, kDup2, kCloseRange, kUnshare, kMountPrivate, kMountMask, kChdir, kRlimit, kDropPrivs,
            kVerifyPrivs, kPrctl, kExecve };
constexpr const char* kStepNames[] = {"setpgid", "dup2", "close_range", "unshare(CLONE_NEWNS)",
                                      "mount / private", "mount mask", "chdir", "setrlimit",
                                      "drop privileges", "verify privileges", "prctl", "execve"};

std::string errstr(const char* what, int e = errno) {
    return std::string(what) + ": " + std::strerror(e);
}

[[noreturn]] void child_fail(int fd, int stage, int step) {
    ChildFailure f{stage, step, errno};
    ssize_t ignored = write(fd, &f, sizeof f);
    (void)ignored;
    _exit(127);
}

bool set_limit(int resource, rlim_t soft, rlim_t hard) {
    rlimit rl{soft, hard};
    return setrlimit(resource, &rl) == 0;
}

// Child side: everything between fork and execve. Only async-signal-safe calls.
[[noreturn]] void child(const Job& job, const char* workdir, const char* exe, int in_fd, int out_fd,
                        int err_fd, int pipe_w, uid_t uid, gid_t gid, pid_t parent, char* const argv[]) {
    const Limits& L = job.limits;
    const rlim_t mem = static_cast<rlim_t>(L.mem_mb) << 20;
    const rlim_t cpu_s = static_cast<rlim_t>((L.cpu_ms + 999) / 1000);
    const int S = kStageSetup;

    if (setpgid(0, 0) != 0) child_fail(pipe_w, S, kSetpgid);
    if (dup2(in_fd, 0) < 0 || dup2(out_fd, 1) < 0 || dup2(err_fd, 2) < 0) child_fail(pipe_w, S, kDup2);
    // Everything >= 3 (incl. the error pipe) closes on exec.
    if (close_range(3, ~0U, CLOSE_RANGE_CLOEXEC) != 0) child_fail(pipe_w, S, kCloseRange);

    // Mount isolation, while still root. A private mount namespace, made private recursively first so
    // nothing mounted here propagates back to the VM (systemd makes / shared), then an empty, read-only,
    // mode-000 tmpfs over the Mac share. The stdio files are already open and the exe is a copy in
    // the workdir, so the child needs nothing under the mask. Any failure: report, never exec.
    if (unshare(CLONE_NEWNS) != 0) child_fail(pipe_w, S, kUnshare);
    if (mount(nullptr, "/", nullptr, MS_REC | MS_PRIVATE, nullptr) != 0) child_fail(pipe_w, S, kMountPrivate);
    if (mount("nj-mask", kMaskPath, "tmpfs", MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC,
              "mode=000,size=4k,nr_inodes=8") != 0)
        child_fail(pipe_w, S, kMountMask);

    // The inherited cwd is the caller's (usually inside the repo, under the mask): leaving it is mandatory.
    if (chdir(workdir) != 0) child_fail(pipe_w, S, kChdir);
    umask(022);

    // Hard limits are set while still root; nj-runner cannot raise them back.
    if (!set_limit(RLIMIT_CPU, cpu_s, cpu_s + 1) ||  // soft -> SIGXCPU, hard -> SIGKILL
        !set_limit(RLIMIT_AS, mem, mem) ||
        !set_limit(RLIMIT_STACK, mem, mem) ||          // stack bounded only by the memory limit
        !set_limit(RLIMIT_FSIZE, static_cast<rlim_t>(L.out_mb) << 20,
                   static_cast<rlim_t>(L.out_mb) << 20) ||
        !set_limit(RLIMIT_NPROC, L.procs, L.procs) ||  // counts all nj-runner processes
        !set_limit(RLIMIT_CORE, 0, 0))
        child_fail(pipe_w, S, kRlimit);

    // Drop privileges: groups, then gid, then uid (order matters).
    if (setgroups(0, nullptr) != 0 || setgid(gid) != 0 || setuid(uid) != 0)
        child_fail(pipe_w, S, kDropPrivs);
    if (getuid() != uid || geteuid() != uid || setuid(0) == 0) {
        errno = EPERM;
        child_fail(pipe_w, S, kVerifyPrivs);
    }
    // setuid binaries can't elevate; die if nj-run dies (PDEATHSIG is reset by setuid, so set after).
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 ||
        prctl(PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0) != 0)
        child_fail(pipe_w, S, kPrctl);
    if (getppid() != parent) _exit(127);

    char* const envp[] = {nullptr};
    execve(exe, argv, envp);  // the workdir copy; argv[0] is still the caller's --exe
    child_fail(pipe_w, kStageExec, kExecve);
}

bool copy_fd(int in, int out) {
    char buf[1 << 16];
    for (;;) {
        ssize_t n = read(in, buf, sizeof buf);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return n == 0;
        for (ssize_t off = 0; off < n;) {
            ssize_t w = write(out, buf + off, static_cast<size_t>(n - off));
            if (w < 0 && errno == EINTR) continue;
            if (w <= 0) return false;
            off += w;
        }
    }
}

// The sudo caller (SUDO_UID/SUDO_GID), or root when nj-run was started as root directly.
void caller_ids(uid_t* uid, gid_t* gid) {
    const char* su = getenv("SUDO_UID");
    const char* sg = getenv("SUDO_GID");
    *uid = su ? static_cast<uid_t>(atol(su)) : 0;
    *gid = sg ? static_cast<gid_t>(atol(sg)) : 0;
}

// Copies the executable into <workdir>/bin/, reading it with the *caller's* file permissions (setfsuid to
// the sudo caller), so nj-run never reads a file the caller couldn't, and the caller's judge dirs can stay
// 0700 (nj-runner can't read other runs' binaries). The copy is owned by nj-runner (chowned) and is 0500
// only if the caller could exec the original (the x bit of the mode class that applies to the caller; any x
// bit for root; not on a noexec mount), else 0400, so a non-executable file still fails execve. It keeps
// the basename of the resolved path, which is what /proc/self/exe showed before (multicall binaries such as
// rust-coreutils dispatch on it).
// -> "" and *dst on success; otherwise the error, with *exe_fault telling whether it's the executable's
// fault (EXEC_FAILED) or ours (ENGINE_ERROR).
std::string copy_exe(const std::string& src, const std::string& workdir, uid_t runner_uid, gid_t runner_gid,
                     std::string* dst, bool* exe_fault) {
    *exe_fault = false;
    uid_t uid;
    gid_t gid;
    caller_ids(&uid, &gid);
    // The bin/ dir and the copy are created as root (inside the nj-runner-owned workdir), then chowned.
    const std::string bindir = workdir + "/bin";
    if (mkdir(bindir.c_str(), 0700) != 0 || chown(bindir.c_str(), runner_uid, runner_gid) != 0)
        return errstr("copy exe: mkdir bin");
    setfsgid(gid);
    setfsuid(uid);
    std::string err;
    int in = -1;
    struct stat st{};
    char* real = nullptr;
    if (setfsuid(static_cast<uid_t>(-1)) != static_cast<int>(uid)) {
        err = "setfsuid failed";
    } else {
        in = open(src.c_str(), O_RDONLY | O_CLOEXEC);  // the only accesses made with the caller's permissions
        real = in >= 0 ? realpath(src.c_str(), nullptr) : nullptr;
        if (in < 0 || fstat(in, &st) != 0 || !real) {
            *exe_fault = true;
            err = errstr("read exe");
        } else if (!S_ISREG(st.st_mode)) {
            *exe_fault = true;
            err = errstr("read exe", EACCES);  // what execve reports for a non-regular file
        }
    }
    setfsuid(0);
    setfsgid(0);
    if (err.empty()) {
        const mode_t x = uid == 0 ? (S_IXUSR | S_IXGRP | S_IXOTH)
                         : st.st_uid == uid ? S_IXUSR : st.st_gid == gid ? S_IXGRP : S_IXOTH;
        struct statvfs vfs{};
        const bool exec_ok = (st.st_mode & x) && fstatvfs(in, &vfs) == 0 && !(vfs.f_flag & ST_NOEXEC);
        const char* base = std::strrchr(real, '/');
        *dst = bindir + "/" + (base ? base + 1 : real);
        int out = open(dst->c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (out < 0 || !copy_fd(in, out) || fchown(out, runner_uid, runner_gid) != 0 ||
            fchmod(out, exec_ok ? 0500 : 0400) != 0)
            err = errstr("copy exe");
        if (out >= 0) close(out);
    }
    std::free(real);
    if (in >= 0) close(in);
    return err;
}

// Replaces *fd (stdin, opened as root) by a root-owned 0444 copy in the workdir when it is a regular file.
// Otherwise the child could reopen /proc/self/fd/0 for writing: that magic link bypasses the mount mask,
// and on the virtiofs share nj-runner appears to own every file. Devices and pipes are kept as they are.
bool copy_stdin(int* fd, const std::string& dst) {
    struct stat st{};
    if (fstat(*fd, &st) != 0) return false;
    if (!S_ISREG(st.st_mode)) return true;
    int out = open(dst.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0444);
    bool ok = out >= 0 && copy_fd(*fd, out) && fchmod(out, 0444) == 0;
    if (out >= 0) close(out);
    if (!ok) return false;
    int ro = open(dst.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (ro < 0) return false;
    close(*fd);
    *fd = ro;
    return true;
}

int open_out(const std::string& path) {
    // 0600 even for an existing file: another run's output must not be readable by nj-runner.
    int fd = open(path.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return fd;
    if (fchmod(fd, 0600) != 0) {
        close(fd);
        return -1;
    }
    // Hand the file to the sudo caller so the judge can read/delete it.
    if (const char* su = getenv("SUDO_UID")) {
        const char* sg = getenv("SUDO_GID");
        if (fchown(fd, static_cast<uid_t>(atol(su)), sg ? static_cast<gid_t>(atol(sg)) : -1) != 0) {
            close(fd);
            return -1;
        }
    }
    return fd;
}

int rm_entry(const char* path, const struct stat*, int, FTW*) {
    remove(path);
    return 0;
}

void remove_tree(const std::string& dir) {
    nftw(dir.c_str(), rm_entry, 16, FTW_DEPTH | FTW_PHYS | FTW_MOUNT);
}

long elapsed_ms(Clock::time_point since) {
    return std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - since).count();
}

Result engine_error(std::string msg) {
    Result r;
    r.status = "ENGINE_ERROR";
    r.error = std::move(msg);
    return r;
}

}  // namespace

namespace {

// True if any non-zombie process has uid as its real, effective, saved or fs uid.
bool any_live_as(uid_t uid) {
    DIR* d = opendir("/proc");
    if (!d) return true;
    bool found = false;
    while (dirent* e = readdir(d)) {
        if (e->d_name[0] < '1' || e->d_name[0] > '9') continue;
        char path[300];
        std::snprintf(path, sizeof path, "/proc/%s/status", e->d_name);
        FILE* f = std::fopen(path, "r");
        if (!f) continue;  // exited meanwhile
        char line[256], state = '?';
        bool owned = false;
        while (std::fgets(line, sizeof line, f)) {
            if (std::strncmp(line, "State:", 6) == 0) {
                std::sscanf(line + 6, " %c", &state);
            } else if (std::strncmp(line, "Uid:", 4) == 0) {
                unsigned u[4] = {};
                std::sscanf(line + 4, "%u %u %u %u", &u[0], &u[1], &u[2], &u[3]);
                for (unsigned x : u) owned = owned || x == uid;
            }
        }
        std::fclose(f);
        if (owned && state != 'Z' && state != 'X') {
            found = true;
            break;
        }
    }
    closedir(d);
    return found;
}

}  // namespace

bool kill_all_as(uid_t uid, gid_t gid) {
    // kill(-1) as uid signals every process uid may signal, i.e. everything it owns,
    // including grandchildren that left the process group. Its return value is useless
    // as a "done" test (it is 0 whenever any other process exists), so verify via /proc.
    const auto start = Clock::now();
    while (any_live_as(uid)) {
        if (elapsed_ms(start) > 2000) return false;
        pid_t h = fork();
        if (h < 0) return false;
        if (h == 0) {
            if (setgroups(0, nullptr) != 0 || setgid(gid) != 0 || setuid(uid) != 0) _exit(2);
            kill(-1, SIGKILL);
            _exit(0);
        }
        int st = 0;
        while (waitpid(h, &st, 0) < 0 && errno == EINTR) {}
        sched_yield();
    }
    return true;
}

Result run(const Job& job, uid_t uid, gid_t gid) {
    const Limits& L = job.limits;

    if (!kill_all_as(uid, gid)) return engine_error("could not clear stale nj-runner processes");

    char tmpl[] = "/tmp/nj-run.XXXXXX";
    if (!mkdtemp(tmpl)) return engine_error(errstr("mkdtemp"));
    const std::string workdir = tmpl;
    if (chown(tmpl, uid, gid) != 0 || chmod(tmpl, 0700) != 0) {
        Result r = engine_error(errstr("chown workdir"));
        remove_tree(workdir);
        return r;
    }

    // The child can't reach the Mac share once masked, so it runs a copy of the executable.
    std::string exe_copy;
    bool exe_fault = false;
    if (std::string e = copy_exe(job.exe, workdir, uid, gid, &exe_copy, &exe_fault); !e.empty()) {
        Result r = engine_error(e);
        if (exe_fault) {
            r.status = "EXEC_FAILED";
        }
        remove_tree(workdir);
        return r;
    }

    // stdio files are opened here, as root and before the child masks anything.
    int in_fd = open(job.stdin_path.c_str(), O_RDONLY | O_CLOEXEC);
    int out_fd = open_out(job.stdout_path);
    int err_fd = open_out(job.stderr_path);
    int pipefd[2] = {-1, -1};
    auto cleanup_fds = [&] {
        for (int fd : {in_fd, out_fd, err_fd, pipefd[0], pipefd[1]})
            if (fd >= 0) close(fd);
    };
    if (in_fd < 0 || out_fd < 0 || err_fd < 0 || !copy_stdin(&in_fd, workdir + "/stdin") ||
        pipe2(pipefd, O_CLOEXEC) != 0) {
        Result r = engine_error(errstr("open stdio files"));
        cleanup_fds();
        remove_tree(workdir);
        return r;
    }

    // Build argv before fork: no allocation in the child.
    std::vector<char*> argv;
    argv.push_back(const_cast<char*>(job.exe.c_str()));
    for (const auto& a : job.args) argv.push_back(const_cast<char*>(a.c_str()));
    argv.push_back(nullptr);

    const pid_t parent = getpid();
    const auto start = Clock::now();
    pid_t pid = fork();
    if (pid < 0) {
        Result r = engine_error(errstr("fork"));
        cleanup_fds();
        remove_tree(workdir);
        return r;
    }
    if (pid == 0)
        child(job, tmpl, exe_copy.c_str(), in_fd, out_fd, err_fd, pipefd[1], uid, gid, parent, argv.data());

    close(pipefd[1]);
    pipefd[1] = -1;
    // Avoid a race with the child's own setpgid so kill(-pid) works immediately.
    setpgid(pid, pid);

    // Blocks until execve succeeds (EOF) or the child reports a failure.
    ChildFailure fail{};
    ssize_t n;
    while ((n = read(pipefd[0], &fail, sizeof fail)) < 0 && errno == EINTR) {}

    bool wall_killed = false;
    if (n == 0) {
        int pidfd = static_cast<int>(syscall(SYS_pidfd_open, pid, 0));
        if (pidfd < 0) {
            kill(-pid, SIGKILL);
        } else {
            for (;;) {
                long left = L.wall_ms - elapsed_ms(start);
                if (left <= 0) {
                    kill(-pid, SIGKILL);
                    wall_killed = true;
                    break;
                }
                pollfd p{pidfd, POLLIN, 0};
                int rc = poll(&p, 1, static_cast<int>(left));
                if (rc > 0) break;  // child exited
                if (rc < 0 && errno != EINTR) {
                    kill(-pid, SIGKILL);
                    break;
                }
            }
            close(pidfd);
        }
    }

    int st = 0;
    rusage ru{};
    while (wait4(pid, &st, 0, &ru) < 0 && errno == EINTR) {}
    Result r;
    r.wall_ms = elapsed_ms(start);
    r.cpu_ms = (ru.ru_utime.tv_sec + ru.ru_stime.tv_sec) * 1000L +
               (ru.ru_utime.tv_usec + ru.ru_stime.tv_usec) / 1000L;
    r.max_rss_kb = ru.ru_maxrss;

    // Grandchildren may have escaped the process group (setsid); kill by uid.
    kill(-pid, SIGKILL);
    bool cleaned = kill_all_as(uid, gid);

    struct stat out_st{};
    fstat(out_fd, &out_st);
    cleanup_fds();
    remove_tree(workdir);

    if (WIFSIGNALED(st)) r.signal = WTERMSIG(st);
    else r.exit_code = WEXITSTATUS(st);

    if (n == static_cast<ssize_t>(sizeof fail)) {
        const bool known_step = fail.step >= 0 && fail.step <= kExecve;
        if (fail.stage == kStageExec) {
            r.status = "EXEC_FAILED";
            r.error = errstr("execve", fail.err);
        } else {
            r.status = "ENGINE_ERROR";
            r.error = errstr(("child setup (" + std::string(known_step ? kStepNames[fail.step] : "?") + ")").c_str(),
                             fail.err);
        }
        r.exit_code = -1;
        r.signal = -1;
    } else if (n != 0) {
        r.status = "ENGINE_ERROR";
        r.error = "short read on exec pipe";
    } else if (r.signal == SIGXCPU || r.cpu_ms > L.cpu_ms) {
        r.status = "TLE_CPU";
    } else if (wall_killed) {
        r.status = "TLE_WALL";
    } else if (r.signal == SIGXFSZ || out_st.st_size > (static_cast<off_t>(L.out_mb) << 20)) {
        r.status = "OUTPUT_LIMIT";
    } else if (r.signal >= 0) {
        r.status = "SIGNALED";
    } else if (r.exit_code != 0) {
        r.status = "NONZERO_EXIT";
    } else {
        r.status = "OK";
    }
    if (!cleaned && r.status != "ENGINE_ERROR") {
        r.status = "ENGINE_ERROR";
        r.error = "nj-runner processes survived cleanup";
    }
    return r;
}

}  // namespace nj
