// Keeps a small host reachable while Virtax is tried on it. Locked in memory, so it still runs under pressure.
// Kills the Virtax services when memory runs out; reboots the host if that does not help within 90 s.
#include <fcntl.h>
#include <glob.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

static char buf[4096];
static const char *slurp(const char *path) {
	int f = open(path, O_RDONLY | O_CLOEXEC);
	ssize_t n = f < 0 ? 0 : read(f, buf, sizeof buf - 1);
	if (f >= 0) close(f);
	buf[n > 0 ? n : 0] = 0;
	return buf;
}
static void put(const char *path, const char *what) {
	int f = open(path, O_WRONLY | O_CLOEXEC);
	if (f >= 0) { if (write(f, what, strlen(what)) < 0) {} close(f); }
}
static long available_mib(void) {
	const char *p = strstr(slurp("/proc/meminfo"), "MemAvailable:");
	return p ? atol(p + 13) / 1024 : 9999;
}
static double full_avg10(void) {
	const char *p = strstr(slurp("/proc/pressure/memory"), "full avg10=");
	return p ? atof(p + 11) : 0;
}
static int kill_virtax(void) {
	glob_t g; int n = 0;
	if (glob("/sys/fs/cgroup/system.slice/virtax-*/cgroup.kill", 0, 0, &g) == 0)
		for (size_t i = 0; i < g.gl_pathc; i++, n++) put(g.gl_pathv[i], "1");
	globfree(&g);
	return n;
}
int main(void) {
	struct sched_param rt = { .sched_priority = 50 };
	int low = 0, stalled = 0, after = 0;
	setvbuf(stdout, 0, _IONBF, 0);
	mlockall(MCL_CURRENT | MCL_FUTURE);
	sched_setscheduler(0, SCHED_FIFO, &rt);
	for (;; sleep(1)) {
		long a = available_mib(); double full = full_avg10();
		low = a < 40 ? low + 1 : 0;
		stalled = full > 70 ? stalled + 1 : 0;
		if (after) {
			// killed before: is the host itself again?
			if (full < 40 && a > 60) after = 0;
			else if (++after > 90) { put("/proc/sysrq-trigger", "s"); sleep(3); put("/proc/sysrq-trigger", "b"); }
			else if (after % 5 == 0) kill_virtax();	// systemd may have started them again
			continue;
		}
		if (low >= 5 || stalled >= 45) {
			int n = kill_virtax();
			if (n) {
				printf("killed %d virtax services: %ld MiB available, full avg10 %.0f\n", n, a, full);
				after = 1; low = stalled = 0;
				if (system("systemctl stop --no-block 'virtax-*'") < 0) {}
			}
		}
	}
}
