# Machine command for an image that boots systemd (MicroShift's image): systemd as PID 1 of its own PID namespace.
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup; mount --make-rshared /; mount -t tmpfs tmpfs /run; mount -t tmpfs tmpfs /tmp; export container=podman; exec unshare --pid --fork --mount-proc /sbin/init
