#!/bin/sh
# An emulated arm64 host (QEMU TCG, no Apple hypervisor) in which KVM works, so Virtax can start machines from points.
# Needs: brew install qemu, a raw disk with Ubuntu 26.04 (disk.raw), a cloud-init image (cidata.iso) and vars.fd (64 MiB of zeros).
# Then install Virtax over ssh on port 2233. Everything works, slowly: never time anything here.
#   -accel tcg              Apple's hypervisor stops when a nested guest is resumed from a point (BUGS.md, B02)
#   virtualization=on       gives the guest EL2, hence /dev/kvm
#   pauth-impdef=on         pointer authentication in the default algorithm takes a large part of TCG's time
cd "${1:?folder with disk.raw, cidata.iso and vars.fd}"
exec qemu-system-aarch64 -M virt,virtualization=on,gic-version=3 -cpu max,pauth-impdef=on,sve=off,sme=off \
  -accel tcg,thread=multi,tb-size=2048 -smp 8 -m 12G \
  -drive if=pflash,format=raw,readonly=on,file="$(brew --prefix)/share/qemu/edk2-aarch64-code.fd" -drive if=pflash,format=raw,file=vars.fd \
  -drive if=none,id=d,file=disk.raw,format=raw,cache=writeback,discard=unmap -device virtio-blk-pci,drive=d \
  -drive if=none,id=c,file=cidata.iso,format=raw,readonly=on -device virtio-blk-pci,drive=c \
  -netdev user,id=n,hostfwd=tcp:127.0.0.1:2233-:22 -device virtio-net-pci,netdev=n \
  -device virtio-rng-pci -display none -serial file:serial.log
