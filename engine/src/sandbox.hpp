#pragma once

#include <string>
#include <sys/types.h>
#include <vector>

namespace nj {

struct Limits {
    long cpu_ms = 0;
    long wall_ms = 0;
    long mem_mb = 0;
    long out_mb = 0;
    long procs = 0;
};

struct Job {
    std::string exe;
    std::vector<std::string> args;  // argv[1..]; argv[0] is exe
    std::string stdin_path, stdout_path, stderr_path;
    Limits limits;
};

struct Result {
    std::string status;  // OK|TLE_CPU|TLE_WALL|SIGNALED|NONZERO_EXIT|OUTPUT_LIMIT|EXEC_FAILED|ENGINE_ERROR
    int exit_code = -1;  // -1 => null
    int signal = -1;     // -1 => null
    long cpu_ms = 0, wall_ms = 0, max_rss_kb = 0;
    std::string error;   // set for EXEC_FAILED / ENGINE_ERROR
};

// Runs job as the unprivileged user `runner`. Caller must be root.
Result run(const Job& job, uid_t runner_uid, gid_t runner_gid);

// SIGKILL every process owned by uid. Returns false if some survived.
bool kill_all_as(uid_t uid, gid_t gid);

}  // namespace nj
