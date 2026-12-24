Two more things from the same nested host (M4 Pro, macOS 27.3, Lima `vz`), for anyone who lands here. I don't think either is a fault in Virtax, so I am not opening issues for them.

**Starting a machine from a point stops the whole outer VM, 2 of 2 times.** With the module above loaded, plain machines, captures, and pause and resume work. A start from a point ends the VM the worker runs in: Apple's `com.apple.Virtualization.VirtualMachine` process stops with `EXC_BREAKPOINT` in

```text
Base::report_fixme_and_trap(unsigned int, char const*, ...)
HvCore::Hypervisor::EmulatedVgic::write_end_of_interrupt_register(…)
Arm::Emulator::write_icc_eoir1_el1(…)
```

which reads like a case Apple's virtual GIC does not implement. I don't know which interrupt state leads to it. Making a new machine from copies of the point's disks works there.

**Guest memory is very slow until it has been walked.** 2 million random reads over 256 MiB took 6 to 53 s in a machine, against 0.016 s on the worker, while plain computing was equally fast. After some passes they took 0.013 s. The worker sees few KVM exits meanwhile, so I suspect the layer below it, but I have not proven that.

Together with the failure above, this makes Apple silicon with nested virtualization unfit as a worker for me, which supports a refusal or a line in the docs.
