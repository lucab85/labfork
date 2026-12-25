// SPDX-License-Identifier: MIT OR GPL-2.0-only
/*
 * labfork_kvm_cmo: development-host workaround for nested KVM on Apple silicon.
 *
 * A guest that runs a cache maintenance instruction (DC ...) on a page of a
 * KVM_MEM_READONLY slot takes a stage-2 abort with ESR.CM=1 and ESR.WnR=1.
 * KVM reads it as a refused write, hands it to io_mem_abort(), finds no valid
 * syndrome (ISV=0) and fails KVM_RUN with -ENOSYS. The VMM then ends the VM.
 *
 * A guest cannot have dirtied a read-only page, so there is nothing for the
 * instruction to write back. This module steps over it, as KVM itself already
 * does for cache maintenance on an address that no slot backs.
 *
 * For a disposable development host only. Not needed on x86-64.
 */
#include <linux/atomic.h>
#include <linux/kprobes.h>
#include <linux/kvm_host.h>
#include <linux/module.h>
#include <asm/kvm_emulate.h>

static atomic64_t skipped = ATOMIC64_INIT(0);

static int skipped_get(char *buffer, const struct kernel_param *kp)
{
	return sysfs_emit(buffer, "%lld\n", atomic64_read(&skipped));
}
static const struct kernel_param_ops skipped_ops = { .get = skipped_get };
module_param_cb(skipped, &skipped_ops, NULL, 0444);

/* int io_mem_abort(struct kvm_vcpu *vcpu, phys_addr_t fault_ipa) */
static int before_io_mem_abort(struct kprobe *p, struct pt_regs *regs)
{
	struct kvm_vcpu *vcpu = (struct kvm_vcpu *)regs->regs[0];

	if (kvm_vcpu_dabt_isvalid(vcpu) || !kvm_vcpu_dabt_is_cm(vcpu))
		return 0;	/* everything else goes on to KVM */

	kvm_incr_pc(vcpu);
	atomic64_inc(&skipped);
	regs->regs[0] = 1;	/* handled: go back into the guest */
	instruction_pointer_set(regs, procedure_link_pointer(regs));
	return 1;		/* the function itself is not run */
}

static struct kprobe probe = {
	.symbol_name = "io_mem_abort",
	.pre_handler = before_io_mem_abort,
};

static int __init cmo_init(void)
{
	return register_kprobe(&probe);
}

static void __exit cmo_exit(void)
{
	unregister_kprobe(&probe);
}

module_init(cmo_init);
module_exit(cmo_exit);
MODULE_LICENSE("Dual MIT/GPL");
MODULE_DESCRIPTION("Step over guest cache maintenance on read-only KVM slots");
