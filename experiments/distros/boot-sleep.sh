# Machine command for an image without an init system (Alpine, for k0s): the install script starts the daemon.
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup; mount --make-rshared /; exec sleep 2147483647
