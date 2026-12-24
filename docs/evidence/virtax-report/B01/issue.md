**Release:** 0.1.20 (`29f5383`), one node from `virtax-install init --example single-node`, Ubuntu 26.04.1, kernel 7.0.0-44-generic, arm64. The node is itself a VM: Lima 2.3.1 (`vz`) with nested virtualization on an Apple M4 Pro, macOS 27.3. The worker is healthy and has `gic-v3`.

None of the `oci` machines I made on this worker starts. The guest's kernel boots, and after about 1.3 seconds `KVM_RUN` fails with `ENOSYS` and the VMM ends the machine. The worker starts it again about every 6 seconds, without end.

### To reproduce

```bash
NET=$(vx network create --name b01 --json | jq -r .id)
BOOT=$(vx disk from-image docker.io/library/busybox:1.37 --architecture arm64 --name b01 --json | jq -r .id)
vx disk wait "$BOOT"
M=$(vx machine create "$BOOT" --name b01 --net "eth0=$NET" --json -- sleep 999 | jq -r .id)
timeout 45 vx machine wait "$M" running
vx machine get "$M"
```

**Expected:** the machine runs.

**Actual:** it stays at `stopped → running`. The VMM's log on the worker (`/run/virtax/vmm/*.log`) says:

```text
20:33:32.118609Z  INFO virtax_vmm::vm: the machine is made how="booted" total_us=12473 …
20:33:32.118643Z  INFO virtax_vmm::orders: the machine is started took_us=18852 paused=false
20:33:33.497885Z ERROR virtax_vmm::orders: the machine crashed machine=mch_b3823f85cb38c9637eb3 reason=cannot run a processor: Function not implemented (os error 38)
```

### Cause, as far as I can trace it

KVM's tracepoints on the worker, at the moment it fails:

```text
1089.525123: kvm_exit: TRAP: HSR_EC: 0x0018 (SYS64), PC: 0xffff800080034a1c
1089.525158: kvm_exit: TRAP: HSR_EC: 0x0024 (DABT_LOW), PC: 0xffff800080034a38
1089.525159: kvm_guest_fault: ipa 0x10c07b3000, hsr 0x92000147, hxfar 0xffff0010407b3000, pc 0xffff800080034a38
1089.525162: kvm_mmio_nisv: ipa 0x000010c07b3000, esr 0x00000092000147, far 0xffff0010407b3000, pc 0xffff800080034a38
1089.525178: sys_ioctl -> 0xffffffffffffffda
```

`0x92000147` has CM and WnR set and ISV clear: the guest ran a cache maintenance instruction, and the abort counts as a write. The address is above the machine's memory, where I take the assets to be: [`show_readonly`](https://github.com/boxd-sh/virtax/blob/v0.1.20/worker/vmm/src/vm/memory.rs#L210) gives them to the guest as a `KVM_MEM_READONLY` slot, and the guest mounts them at `/virtax` as erofs with `dax=always`. KVM refuses the write to a read-only slot, has no syndrome to emulate it with, and returns `ENOSYS`.

I have not worked out why this guest needs the instruction here. arm64 kernels skip some cache maintenance by what `CTR_EL0` says, so it may depend on the processor. I have no other arm64 host to compare with, so I can't say whether bare metal is affected.

### What confirms it

I loaded a small kernel module on the worker, a kprobe on `io_mem_abort` that steps over the instruction when the abort is cache maintenance without a valid syndrome, and leaves everything else to KVM. Nothing else changed:

| rounds of the script above | started |
|---|---|
| without the module | 0 of 3 |
| with the module | 3 of 3 |

<details><summary>The module's handler</summary>

```c
/* int io_mem_abort(struct kvm_vcpu *vcpu, phys_addr_t fault_ipa) */
static int before_io_mem_abort(struct kprobe *p, struct pt_regs *regs)
{
	struct kvm_vcpu *vcpu = (struct kvm_vcpu *)regs->regs[0];

	if (kvm_vcpu_dabt_isvalid(vcpu) || !kvm_vcpu_dabt_is_cm(vcpu))
		return 0;	/* everything else goes on to KVM */

	kvm_incr_pc(vcpu);
	regs->regs[0] = 1;	/* handled: go back into the guest */
	instruction_pointer_set(regs, procedure_link_pointer(regs));
	return 1;
}
```

</details>

That is a way to see the cause, not a fix I propose. You may know a better place, in how the assets are shown to the guest or in the guest's kernel.

I know that Apple silicon under nested virtualization is not a host you say you test. If it is not meant to work, a refusal in `virtax-install`'s checks or a line in the docs would help too.

I found this while testing my hackathon entry, and worked on it with Claude Code. Every output above is from my runs.
