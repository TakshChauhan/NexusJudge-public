"""Host configuration the project relies on (inside the nexus VM)."""

import re
from pathlib import Path


def test_auth_log_rotation_is_size_capped():
    """Every nj-run call goes through sudo-rs, which always logs (no !syslog setting), so auth.log is capped
    by size instead: logrotate's rsyslog block that covers it has maxsize (DECISIONS.md, 2026-10-31)."""
    text = Path("/etc/logrotate.d/rsyslog").read_text()
    blocks = re.findall(r"((?:^/var/log/\S+\n)+)\{(.*?)\}", text, re.M | re.S)
    body = next(b for files, b in blocks if "/var/log/auth.log" in files.split())
    m = re.search(r"^\s*maxsize\s+(\d+)([kMG]?)\s*$", body, re.M)
    assert m, "auth.log's logrotate block has no maxsize"
    size = int(m.group(1)) * {"": 1, "k": 2**10, "M": 2**20, "G": 2**30}[m.group(2)]
    assert size <= 100 * 2**20


def test_logrotate_runs_hourly():
    """maxsize is only checked when logrotate runs; an eval can add > 50 MB within a day, so the timer is
    overridden to hourly (/etc/systemd/system/logrotate.timer.d/hourly.conf)."""
    import subprocess
    out = subprocess.run(["systemctl", "show", "logrotate.timer", "-p", "TimersCalendar"],
                         capture_output=True, text=True).stdout
    assert "OnCalendar=*-*-* *:00:00 ;" in out, out  # systemd normalises "hourly" to this
