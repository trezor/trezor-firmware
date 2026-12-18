/*
 * This file is part of the Trezor project, https://trezor.io/
 *
 * Copyright (c) SatoshiLabs
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#ifdef KERNEL_MODE

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <sys/applet.h>
#include <sys/bootutils.h>
#include <sys/irq.h>
#include <sys/linker_utils.h>
#include <sys/mpu.h>
#include <sys/syscall.h>
#include <sys/syscall_ipc.h>
#include <sys/sysevent_source.h>
#include <sys/systask.h>
#include <sys/system.h>
#include <sys/systimer.h>

#if defined(__ARM_FEATURE_CMSE) && ((__ARM_FEATURE_CMSE & 1U) != 0)
#include <arm_cmse.h>
#endif

// Disable stack protector for this file since it  may interfere
// with the stack manipulation and fault handling
#pragma GCC optimize("no-stack-protector")

#define STK_FRAME_R0 0
#define STK_FRAME_R1 1
#define STK_FRAME_R2 2
#define STK_FRAME_R3 3
#define STK_FRAME_R12 4
#define STK_FRAME_LR 5
#define STK_FRAME_RET_ADDR 6
#define STK_FRAME_XPSR 7

// Task scheduler state
typedef struct {
  // Error handler called when a kernel task terminates
  systask_error_handler_t error_handler;
  // Background kernel task
  systask_t kernel_task;
  // Currently running task
  systask_t* active_task;
  // Task to be scheduled next
  systask_t* waiting_task;
  // Bitmap of used task IDs
  uint32_t task_id_map;
  // Watchdog timer
  systimer_t* watchdog;

} systask_scheduler_t;

static systask_scheduler_t g_systask_scheduler = {
    // This static initialization is required for exception handling
    // to function correctly before the scheduler is initialized.
    .active_task = &g_systask_scheduler.kernel_task,
    .waiting_task = &g_systask_scheduler.kernel_task,
    .task_id_map = 0x00000001,  // Kernel task is always present
    .kernel_task = {
        .initialized = true,
        .sp_lim = (uint32_t)&_stack_section_start,
        .id = 0,  // Kernel task ID == 0
        .stack_base = (uint32_t)&_stack_section_start,
        .stack_end = (uint32_t)&_stack_section_end,
    }};

// forward declaration
#ifdef USE_APPLETS
static void systask_watchdog_callback(void* arg);
#endif

void systask_scheduler_init(systask_error_handler_t error_handler) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  memset(scheduler, 0, sizeof(systask_scheduler_t));

  scheduler->error_handler = error_handler;
  scheduler->active_task = &scheduler->kernel_task;
  scheduler->waiting_task = scheduler->active_task;
  scheduler->task_id_map = 0x00000001;  // Kernel task is always present

  scheduler->kernel_task.initialized = true;
  scheduler->kernel_task.sp_lim = (uint32_t)&_stack_section_start;
  scheduler->kernel_task.stack_base = (uint32_t)&_stack_section_start;
  scheduler->kernel_task.stack_end = (uint32_t)&_stack_section_end;

  // SVCall priority should be the lowest since it is
  // generally a blocking operation
  NVIC_SetPriority(SVCall_IRQn, IRQ_PRI_LOWEST);
  NVIC_SetPriority(PendSV_IRQn, IRQ_PRI_LOWEST);
  NVIC_SetPriority(DebugMonitor_IRQn, IRQ_PRI_LOWEST);

  // Enable BusFault and UsageFault handlers
  SCB->SHCSR |= (SCB_SHCSR_USGFAULTENA_Msk | SCB_SHCSR_BUSFAULTENA_Msk);

#if defined(__ARM_FEATURE_CMSE) && (__ARM_FEATURE_CMSE == 3U)
  // Enable SecureFault handler
  SCB->SHCSR |= SCB_SHCSR_SECUREFAULTENA_Msk;
#endif

  // Enable DebugMonitor so the kernel can handle unprivileged BKPT
  // instructions without a HardFault.
  // On devices with a Secure Monitor, this requires RDP level 0.5 or higher.
  // At RDP level 0, DebugMonitor is routed to Secure state instead.
  // A breakpoint then causes a reboot with RSOD.
  CoreDebug->DEMCR |= CoreDebug_DEMCR_MON_EN_Msk;

#ifdef USE_APPLETS
  scheduler->watchdog = systimer_create(systask_watchdog_callback, NULL);
  ensure_true(scheduler->watchdog != NULL, "Failed to create watchdog timer");
#endif
}

#ifdef USE_APPLETS
void systask_enable_tls(systask_t* task, mpu_area_t tls) {
  ensure((tls.size <= sizeof(task->tls_copy)) * sectrue, "TLS area too large");
  task->tls_addr = (void*)tls.start;
  task->tls_size = tls.size;
}
#endif  // USE_APPLETS

#ifdef USE_APPLETS
void systask_enable_watchdog(systask_t* task, ticks_t timeout) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;
  if (task != &scheduler->kernel_task && timeout > 0) {
    task->watchdog_timeout = timeout;
  }
}
#endif

systask_t* systask_active(void) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  return scheduler->active_task;
}

systask_t* systask_kernel(void) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  return &scheduler->kernel_task;
}

#ifdef USE_APPLETS
static void systask_yield(void) {
  bool handler_mode = (__get_IPSR() & IPSR_ISR_Msk) != 0;

  if (handler_mode) {
    SCB->ICSR |= SCB_ICSR_PENDSVSET_Msk;
    __DSB();
  } else {
    // SVC_SYSTASK_YIELD is the only SVC that is allowed to be invoked from
    // kernel itself, and it is used to start the unprivileged application code.
    __asm__ volatile("svc %[svid]\n"
                     :  // no output
                     : [svid] "i"(SVC_SYSTASK_YIELD)
                     : "memory");
  }
}

void systask_yield_to(systask_t* task) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  if (!systask_is_alive(task)) {
    error_shutdown("Yield to dead task");
  }

  irq_key_t irq_key = irq_lock();
  scheduler->waiting_task = task;
  irq_unlock(irq_key);

  systask_yield();
}
#endif

systask_id_t systask_id(const systask_t* task) { return task->id; }

#ifdef USE_APPLETS

static systask_id_t systask_get_unused_id(void) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;
  systask_id_t id = 0;
  while (++id < SYSTASK_MAX_TASKS) {
    if ((scheduler->task_id_map & (1 << id)) == 0) {
      scheduler->task_id_map |= (1 << id);
      break;
    }
  }
  return id;
}

bool systask_init(systask_t* task, uint32_t stack_base, uint32_t stack_size,
                  uint32_t sb_addr, void* applet) {
  systask_id_t id = systask_get_unused_id();
  if (id >= SYSTASK_MAX_TASKS) {
    return false;
  }

  memset(task, 0, sizeof(systask_t));
  task->sp = stack_base + stack_size;
  task->sp_lim = stack_size > 1024 ? stack_base + 256 : stack_base;
#if !defined(__ARM_FEATURE_CMSE) || (__ARM_FEATURE_CMSE == 3U)
  task->exc_return = 0xFFFFFFED;  // Secure Thread mode, use PSP, pop FP context
#else
  task->exc_return = 0xFFFFFFAC;  // Thread mode, use PSP, pop FP context
#endif
  task->id = id;
  task->stack_base = stack_base;
  task->stack_end = stack_base + stack_size;
  task->mpu_mode = MPU_MODE_APP;
  task->applet = applet;
  task->sb_addr = sb_addr;

  task->initialized = true;

  // Notify all event sources about the task creation
  sysevents_notify_task_created(task);

  return true;
}

void systask_set_mpu(systask_t* task) {
  if (task->applet != NULL) {
    applet_t* applet = (applet_t*)task->applet;
    mpu_set_active_applet(&applet->layout,
                          applet->privileges.framebuffer_access == sectrue);
  }
}

uint32_t* systask_push_data(systask_t* task, const void* data, size_t size) {
  if (task->sp < task->sp_lim) {
    // Stack overflow
    return NULL;
  }

  uint32_t stack_remaining = task->sp - task->sp_lim;

  if (stack_remaining < size) {
    // Not enough space on the stack
    return NULL;
  }

  task->sp -= size;

  if (data != NULL) {
    memcpy((void*)task->sp, data, size);
  } else {
    memset((void*)task->sp, 0, size);
  }

  return (void*)task->sp;
}

void systask_pop_data(systask_t* task, size_t size) { task->sp += size; }

bool systask_push_call(systask_t* task, void* entrypoint, uintptr_t arg1,
                       uintptr_t arg2, uintptr_t arg3) {
  systask_set_mpu(task);

  uint32_t original_sp = task->sp;

  // Align stack pointer to 8 bytes
  task->sp &= ~7;

  // FP extension context
  if (systask_push_data(task, NULL, 0x48) == NULL) {
    goto cleanup;
  }

  // Standard exception frame
  uint32_t* stk_frame = systask_push_data(task, NULL, 0x20);
  if (stk_frame == NULL) {
    goto cleanup;
  }

  // Registers r4-r11
  uint32_t regs[8] = {0};
  regs[9 - 4] = task->sb_addr;  // r9 = Static base address
  if (systask_push_data(task, regs, 0x20) == NULL) {
    goto cleanup;
  }

  // Registers s16-s31
  if (systask_push_data(task, NULL, 0x40) == NULL) {
    goto cleanup;
  }

  // Return to thread mode, use PSP, pop FP context
#if !defined(__ARM_FEATURE_CMSE) || (__ARM_FEATURE_CMSE == 3U)
  task->exc_return = 0xFFFFFFED;
#else
  task->exc_return = 0xFFFFFFAC;
#endif

  stk_frame[STK_FRAME_R0] = arg1;
  stk_frame[STK_FRAME_R1] = arg2;
  stk_frame[STK_FRAME_R2] = arg3;
  stk_frame[STK_FRAME_RET_ADDR] = (uint32_t)entrypoint & ~1;
  stk_frame[STK_FRAME_XPSR] = 0x01000000;  // T (Thumb state) bit set

  return true;

cleanup:
  task->sp = original_sp;
  return false;
}

uint32_t systask_invoke_callback(systask_t* task, uintptr_t arg1,
                                 uintptr_t arg2, uintptr_t arg3,
                                 void* callback) {
  uint32_t original_sp = task->sp;

  if (task->killed) {
    // Invoking a callback on a killed task
    error_shutdown("Callback to killed task");
  }

  if (!systask_push_call(task, callback, arg1, arg2, arg3)) {
    // There is not enough space on the unprivileged stack
    error_shutdown("Callback stack low");
  }

  // This flag signals that the task is currently executing a callback.
  // Is reset by proper return from the callback via
  // return_from_unprivileged_callback() function.
  task->in_callback = true;

  systask_yield_to(task);

  if (task->killed) {
    // Task was killed while executing the callback
    error_shutdown("Callback crashed");
  }

  if (task->in_callback) {
    // Unprivileged stack pointer contains unexpected value.
    // This is likely a sign of a unexpected task switch during the
    // callback execution (e.g. by a system call).
    error_shutdown("Callback invalid op");
  }

  uint32_t retval = systask_get_r0(task);

  task->sp = original_sp;
  return retval;
}

void systask_set_r0r1(systask_t* task, uint32_t r0, uint32_t r1) {
  uint32_t* stack = (uint32_t*)task->sp;

  if ((task->exc_return & 0x10) == 0) {
    stack += 16;  // Skip the FP context S16-S32
    stack += 8;   // Skip R4-R11
  }

  systask_set_mpu(task);

  stack[STK_FRAME_R0] = r0;
  stack[STK_FRAME_R1] = r1;
}

uint32_t systask_get_r0(systask_t* task) {
  uint32_t* stack = (uint32_t*)task->sp;

  if ((task->exc_return & 0x10) == 0) {
    stack += 16;  // Skip the FP context S16-S32
    stack += 8;   // Skip R4-R11
  }

  return stack[STK_FRAME_R0];
}

#endif  // USE_APPLETS

static void systask_kill(systask_t* task) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  systask_print_pminfo(task);

  task->killed = 1;

#ifdef USE_APPLETS
  if (task != &scheduler->kernel_task) {
    // Free task ID
    scheduler->task_id_map &= ~(1 << task->id);
    // Notify all event sources about the task termination
    sysevents_notify_task_killed(task);

    if (task == scheduler->active_task) {
      // The killed task may have an SVC call that is still pending
      // (its entry was interrupted by a fault or by an IRQ). Cancel it,
      // otherwise the SVC handler would run before PendSV and execute
      // the syscall for a task that no longer exists.
      SCB->SHCSR &= ~SCB_SHCSR_SVCALLPENDED_Msk;
      // Switch to the kernel task
      systask_yield_to(&scheduler->kernel_task);
    }
    return;
  }
#endif

  // Call panic handler
  if (scheduler->error_handler != NULL) {
    scheduler->error_handler(&task->pminfo);
  }

  // We reach this point only if error_handler is NULL or
  // if it returns. Neither is expected to happen.
  reboot_device();
}

bool systask_is_alive(const systask_t* task) {
  return task->initialized && !task->killed;
}

void systask_exit(systask_t* task, int exit_code) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  if (task == NULL) {
    bool handler_mode = (__get_IPSR() & IPSR_ISR_Msk) != 0;
    task = handler_mode ? &scheduler->kernel_task : scheduler->active_task;
  }

  systask_postmortem_t* pminfo = &task->pminfo;

  memset(pminfo, 0, sizeof(systask_postmortem_t));
  pminfo->reason = TASK_TERM_REASON_EXIT;
  pminfo->privileged = (task == &scheduler->kernel_task);
  pminfo->exit.code = exit_code;

  systask_kill(task);
}

void systask_exit_error(systask_t* task, const char* title, size_t title_len,
                        const char* message, size_t message_len,
                        const char* footer, size_t footer_len) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  if (task == NULL) {
    bool handler_mode = (__get_IPSR() & IPSR_ISR_Msk) != 0;
    task = handler_mode ? &scheduler->kernel_task : scheduler->active_task;
  }

  systask_postmortem_t* pminfo = &task->pminfo;

  memset(pminfo, 0, sizeof(systask_postmortem_t));
  pminfo->reason = TASK_TERM_REASON_ERROR;
  pminfo->privileged = (task == &scheduler->kernel_task);

  if (title != NULL) {
    size_t len = MIN(title_len, sizeof(pminfo->error.title) - 1);
    strncpy(pminfo->error.title, title, len);
  }

  if (message != NULL) {
    size_t len = MIN(message_len, sizeof(pminfo->error.message) - 1);
    strncpy(pminfo->error.message, message, len);
  }

  if (footer != NULL) {
    size_t len = MIN(footer_len, sizeof(pminfo->error.footer) - 1);
    strncpy(pminfo->error.footer, footer, len);
  }

  systask_kill(task);
}

void systask_exit_fatal(systask_t* task, const char* message,
                        size_t message_len, const char* file, size_t file_len,
                        int line) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  if (task == NULL) {
    bool handler_mode = (__get_IPSR() & IPSR_ISR_Msk) != 0;
    task = handler_mode ? &scheduler->kernel_task : scheduler->active_task;
  }

  systask_postmortem_t* pminfo = &task->pminfo;

  memset(pminfo, 0, sizeof(systask_postmortem_t));
  pminfo->reason = TASK_TERM_REASON_FATAL;
  pminfo->privileged = (task == &scheduler->kernel_task);

  if (message != NULL) {
    size_t len = MIN(message_len, sizeof(pminfo->fatal.expr) - 1);
    strncpy(pminfo->fatal.expr, message, len);
  }

  if (file != NULL) {
    size_t len = MIN(file_len, sizeof(pminfo->fatal.file) - 1);
    strncpy(pminfo->fatal.file, file, len);
  }

  pminfo->fatal.line = line;

  systask_kill(task);
}

static uint32_t get_return_addr(bool secure, bool privileged, uint32_t sp) {
  // Ensure the stack pointer is aligned to 8 bytes (required for a
  // valid exception frame). If it isn’t aligned, we can’t reliably index
  // into the stacked registers.
  if (!IS_ALIGNED(sp, 8)) {
    return 0;
  }

  // Get the pointer to thte return address in the stack frame.
  uint32_t* ret_addr = &((uint32_t*)sp)[STK_FRAME_RET_ADDR];

  // Verify that ret_addr is in a readable region for
  // the context that caused the exception.

#if defined(__ARM_FEATURE_CMSE) && ((__ARM_FEATURE_CMSE & 1U) != 0)
  // Prepare flags for cmse_check_address_range()
  // - CMSE_MPU_READ indicates we only need read access
  // - CMSE_MPU_UNPRIV if the fault originated from an unprivileged context
  // - CMSE_NONSECURE if the fault originated from Non-Secure state
  uint32_t flags = CMSE_MPU_READ;
  if (!privileged) {
    flags |= CMSE_MPU_UNPRIV;
  }
#if (__ARM_FEATURE_CMSE & 2U) != 0
  if (!secure) {
    flags |= CMSE_NONSECURE;
  }
#endif
#endif

  // We checked that ret_addr is valid, but the kernel/secmon may not
  // have access to the entire memory region where the stack resides =>
  // we need to temporarily reconfigure the MPU to read the return address.

#ifdef SECMON
  if (!cmse_check_address_range(ret_addr, sizeof(uint32_t), flags)) {
    return 0;
  }

  uint32_t addr = 0;

  if (secure) {
    // Secure context => the stack is in the secmon's own RAM, which is
    // always accessible in MPU_MODE_DEFAULT.
    mpu_mode_t mode = mpu_reconfig(MPU_MODE_DEFAULT);
    addr = *ret_addr;
    mpu_restore(mode);
  } else {
    // Non-Secure context => read through the Non-Secure alias (bit 28
    // cleared). The bus transaction is then Non-Secure and the GTZC rejects
    // it for any Secure-attributed memory, regardless of the checks above.
    // (FIH)
    // The pointer is volatile to hide the masked value from the optimizer,
    // otherwise the compiler proves that bit 28 is clear and removes the
    // check below. (FIH)
    uint32_t* volatile ns_ptr = (uint32_t*)((uint32_t)ret_addr & ~(1 << 28));

    // The MPU must be disabled since the NS stack (e.g. in the app arena)
    // is not necessarily covered by the secmon's MPU regions.
    mpu_mode_t mode = mpu_reconfig(MPU_MODE_DISABLED);
    addr = *ns_ptr;
    mpu_restore(mode);

    if (((uint32_t)ns_ptr & (1 << 28)) != 0) {
      // Alias masking was bypassed, discard the value (FIH)
      return 0;
    }

    if (!cmse_check_address_range(ret_addr, sizeof(uint32_t), flags)) {
      // The first check was bypassed, discard the value (FIH)
      return 0;
    }
  }

  // A genuine return address points to a 2-byte aligned instruction that
  // is readable by the faulting context. Anything else is not a return
  // address and must not reach the post-mortem info (and the RSOD). (FIH)
  if ((addr & 1) != 0) {
    return 0;
  }

#else
  systask_scheduler_t* sched = &g_systask_scheduler;
  systask_t* task = privileged ? &sched->kernel_task : sched->active_task;

  // Check if the pointer is inside the current task’s stack boundaries.
  if (ret_addr < (uint32_t*)task->stack_base ||
      ret_addr >= (uint32_t*)(task->stack_end)) {
    return 0;
  }

  // In kernel mode, we can setup the MPU according to the privilege level
  // to safely read the return address. For unprivileged task,
  // we use LDRT to not read anything from privileged memory.
  mpu_mode_t mode = mpu_reconfig(privileged ? MPU_MODE_DEFAULT : MPU_MODE_APP);

#if defined(__ARM_FEATURE_CMSE) && ((__ARM_FEATURE_CMSE & 1U) != 0)
  // Check if the return address first to prevent any invalid memory access
  // that would lead into a hard fault.
  if (!cmse_check_address_range(ret_addr, sizeof(uint32_t), flags)) {
    mpu_restore(mode);
    return 0;
  }
#endif
  uint32_t addr = privileged ? *ret_addr : __LDRT(ret_addr);
  mpu_restore(mode);
#endif

  return addr;
}

// Terminate task from fault/exception handler
//
// `msp` and `exc_return` describe the context in which the exception
// occurred. The task that was running at that time is recorded in the
// postmortem info. If `kernel_fatal` is set, the kernel task is terminated
// regardless of which task was running (used for system-level events
// like NMI that cannot be attributed to the running task).
static void systask_exit_fault_ex(uint32_t msp, uint32_t exc_return,
                                  bool kernel_fatal) {
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_DEFAULT);

  bool privileged = (exc_return & 0x4) == 0;
  uint32_t sp = privileged ? msp : __get_PSP();

#if defined(__ARM_FEATURE_CMSE) && (__ARM_FEATURE_CMSE == 3U)
  bool secure = (exc_return & 0x40) != 0;
  if (!secure) {
    bool handler_mode = (exc_return & 0x8) == 0;
    bool msp_used = (__TZ_get_CONTROL_NS() & CONTROL_SPSEL_Msk) == 0;
    privileged = handler_mode || msp_used;
    sp = privileged ? __TZ_get_MSP_NS() : __TZ_get_PSP_NS();
  }
#else
  bool secure = false;
#endif

  systask_scheduler_t* scheduler = &g_systask_scheduler;

  uint32_t cfsr = SCB->CFSR;
  int32_t irqn = (int32_t)(__get_IPSR() & IPSR_ISR_Msk) - 16;

#ifdef USE_APPLETS
  if (irqn == MemoryManagement_IRQn && privileged &&
      (cfsr & SCB_CFSR_MLSPERR_Msk) != 0 &&
      scheduler->active_task != &scheduler->kernel_task) {
    // Lazy FP state preservation failed. The FP registers are saved to
    // the exception frame of the unprivileged task when the first FP
    // instruction is executed in handler mode, so the fault is taken
    // from a privileged context although it's caused by the invalid
    // stack of the unprivileged task.
    //
    // FPCCR can't be used to identify the owner of the frame. If the
    // fault was raised with exceptions masked (e.g. inside irq_lock()),
    // it's just pended, the FP instruction is completed and the fault is
    // taken later. FPCCR then already describes the frame of this
    // handler.
    //
    // As a consequence, the task is blamed even if the failed frame
    // belongs to the kernel (nested handlers using FP). This is
    // acceptable: kernel frames live on the main stack right above the
    // already pushed basic frame, so they can fail only if the kernel
    // itself is broken (main stack underflow or inaccessible). Then the
    // task is killed by mistake, but the kernel faults again right after
    // that anyway.
    privileged = false;
    sp = __get_PSP();

    uint32_t user_lsp = FPU_FPCCR_LSPACT_Msk | FPU_FPCCR_USER_Msk;
    if ((FPU->FPCCR & user_lsp) == user_lsp) {
      // The lazy save to the task frame is still pending. Drop it,
      // otherwise it would be retried (and fault again) when the
      // interrupted FP instruction is restarted.
      FPU->FPCCR &= ~FPU_FPCCR_LSPACT_Msk;
    }
  }
#endif

  // Task that was running when the exception occurred
  systask_t* origin =
      privileged ? &scheduler->kernel_task : scheduler->active_task;

  // Task to be terminated
  systask_t* task = kernel_fatal ? &scheduler->kernel_task : origin;

  systask_postmortem_t* pminfo = &task->pminfo;

  // Do not overwrite the reason if it is already set to fault
  // (exception handlers may call this function multiple times, and
  //  we want to preserve the first reason)
  if (pminfo->reason != TASK_TERM_REASON_FAULT) {
    pminfo->reason = TASK_TERM_REASON_FAULT;
    pminfo->privileged = privileged;
    pminfo->fault.pc = get_return_addr(secure, privileged, sp);
    pminfo->fault.sp = sp;
#if !(defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__))
    pminfo->fault.sp_lim = origin->sp_lim;
#endif
    pminfo->fault.irqn = irqn;
    pminfo->fault.cfsr = cfsr;
    pminfo->fault.mmfar = SCB->MMFAR;
    pminfo->fault.bfar = SCB->BFAR;
    pminfo->fault.hfsr = SCB->HFSR;
#if defined(__ARM_FEATURE_CMSE)
#if (__ARM_FEATURE_CMSE == 3U)
    pminfo->fault.sfsr = SAU->SFSR;
    pminfo->fault.sfar = SAU->SFAR;
#else
    pminfo->fault.sfsr = 0;
    pminfo->fault.sfar = 0;
#endif
#endif
  }

  // Clear the sticky fault status bits (write 1 to clear) so they are
  // not attributed to a later, unrelated fault
  SCB->CFSR = cfsr;

  systask_kill(task);

  mpu_restore(mpu_mode);
}

#ifdef USE_APPLETS
static void systask_switch_to_kernel(void);
#endif

// Terminate active task from fault/exception handler
// (entered directly from the naked exception handlers)
__attribute((used)) static void systask_exit_fault(uint32_t msp,
                                                   uint32_t exc_return) {
  systask_exit_fault_ex(msp, exc_return, false);

  // If the kernel task was terminated, we never get here.

#ifdef USE_APPLETS
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  bool thread_mode = (exc_return & 0x8) != 0;

  // If the fault was taken from handler mode (lazy FP state preservation
  // fault), we just return to the interrupted handler. The exception return
  // to the kernel task is not possible while another handler is active and
  // the killed task is switched out by the pending PendSV.

  if (scheduler->active_task->killed && thread_mode) {
    // The task was killed, so we have to switch to the kernel task.
    //
    // We can't just rely on the PendSV pended by `systask_kill()` and
    // return from this handler. The task's stack frame may be unusable
    // (e.g. the fault happened while the frame was being pushed during
    // SVC entry). The CPU always tries to pop that frame before it
    // takes the pending PendSV, the pop faults again, and we would end
    // up here forever without the kernel ever getting control.
    //
    // Instead, switch to the kernel task directly. Its context is restored
    // and the exception return is done with the kernel's EXC_RETURN, so the
    // killed task's frame is never touched.
    systask_switch_to_kernel();
  }
#endif
}

#ifdef USE_APPLETS

static void systask_watchdog_callback(void* arg) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  systask_t* task = scheduler->active_task;

  // This routine is called as a systimer callback, so
  // it can be preempted only by faults and NMI.

  if (task->watchdog_timeout == 0) {
    // Stale expiration, the active task (e.g. kernel) is not watched
    return;
  }

  if (task->killed) {
    // Already killed, re-killing would overwrite the real pminfo reason
    return;
  }

  if (scheduler->waiting_task != task) {
    // The task already yielded, PendSV will switch it out and unset timer
    return;
  }

  if ((SCB->ICSR & SCB_ICSR_RETTOBASE_Msk) == 0 || task->in_callback) {
    // SVC_Handler is running a syscall for this task or the kernel is
    // waiting for a callback return, retry shortly
    systimer_set(scheduler->watchdog, 1);
    return;
  }

  systask_postmortem_t* pminfo = &task->pminfo;
  memset(pminfo, 0, sizeof(systask_postmortem_t));
  pminfo->reason = TASK_TERM_REASON_WATCHDOG;
  systask_kill(task);
}

// C part of PendSV handler that switches tasks
//
// `sp` is the stack pointer of the current task
// `sp_lim` is the stack pointer limit of the current task
// `exc_return` is the execution state of the current task
//
// Returns the context struct of the next task
__attribute((no_stack_protector, used)) static uint32_t scheduler_pendsv(
    uint32_t sp, uint32_t sp_lim, uint32_t exc_return) {
  systask_scheduler_t* scheduler = &g_systask_scheduler;

  IRQ_LOG_ENTER();

  // Save the current task context
  systask_t* prev_task = scheduler->active_task;

  if (prev_task->watchdog_timeout != 0) {
    systimer_unset(scheduler->watchdog);
  }

  prev_task->sp = sp;
#if defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__)
  // sp_lim is not valid on ARMv7-M
  prev_task->sp_lim = sp_lim;
#endif
  prev_task->exc_return = exc_return;

  systask_id_t prev_task_id = *(volatile systask_id_t*)&prev_task->id;  // FIH
  if (prev_task == &scheduler->kernel_task && prev_task_id == 0) {      // FIH
    // Save the MPU mode of the kernel task
    // (other tasks can't switch its MPU mode)
    prev_task->mpu_mode = mpu_get_mode();
  } else if (prev_task->mpu_mode != mpu_get_mode()) {
    // Shut down immediately if the MPU mode of the previous task has
    // changed unexpectedly. (FIH)
    error_shutdown("MPU mode changed unexpectedly");
  }

  if (prev_task->tls_size != 0) {
    systask_set_mpu(prev_task);
    // Save the TLS of the previous task
    memcpy(prev_task->tls_copy, prev_task->tls_addr, prev_task->tls_size);
  }

  // Switch to the next task
  scheduler->active_task = scheduler->waiting_task;

  // Load the scheduled task context
  systask_t* next_task = scheduler->active_task;

  // Lower the privilege level initially (FIH)
  uint32_t control = __get_CONTROL();
  control |= CONTROL_nPRIV_Msk;
  __set_CONTROL(control);

  // Set task privilege level
  systask_id_t next_task_id = *(volatile systask_id_t*)&next_task->id;  // FIH
  if (next_task == &scheduler->kernel_task && next_task_id == 0) {
    control &= ~CONTROL_nPRIV_Msk;
    __set_CONTROL(control);
  }

  // Check if the privilege level is correct for the next task (FIH)
  control = __get_CONTROL();
  if ((control & CONTROL_nPRIV_Msk) == 0 &&
      next_task != &scheduler->kernel_task) {
    error_shutdown("Privileged task is not the kernel task");
  }

  // Setup the MPU for the new task
  mpu_reconfig(next_task->mpu_mode);

  systask_set_mpu(next_task);

  if (next_task->tls_size != 0) {
    // Restore the TLS of the next task
    memcpy(next_task->tls_addr, next_task->tls_copy, next_task->tls_size);
  }

  if (next_task->watchdog_timeout != 0) {
    systimer_set(scheduler->watchdog, next_task->watchdog_timeout);
  }

  IRQ_LOG_EXIT();

  return (uint32_t)next_task;
}

// Switches to the waiting task and performs the exception return into it
//
// `sp`, `sp_lim` and `exc_return` describe the saved context of the
// active task (all zero if the context was not saved because the task
// was killed). Must be entered from handler mode and never returns.
__attribute__((naked, noreturn, no_stack_protector, used)) static void
systask_switch_context(uint32_t sp, uint32_t sp_lim, uint32_t exc_return) {
  __asm__ volatile(
      "BL       scheduler_pendsv   \n"  // Save SP value of current task
      "LDR      LR, [R0, #8]       \n"  // Get the EXC_RETURN value
      "LDR      R1, [R0, #4]       \n"  // Get the SP_LIM value
      "LDR      R0, [R0, #0]       \n"  // Get the SP value

      "TST      LR, #0x10          \n"  // Check EXC_RETURN.Ftype bit to see if
                                        // the next thread has a FP context
      "IT       EQ                 \n"
      "VLDMIAEQ R0!, {S16-S31}     \n"  // If so, restore S16-S31
      "LDMIA    R0!, {R4-R11}      \n"  // Restore R4-R11

      "TST      LR, #0x4           \n"  // Return stack (1=>PSP, 0=>MSP)
#if defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__)
      "ITEE     EQ                 \n"
      "MSREQ    MSP, R0            \n"  // Update MSP
      "MSRNE    PSPLIM, R1         \n"  // Update PSPLIM & PSP
      "MSRNE    PSP, R0            \n"
#else
      "ITE      EQ                 \n"
      "MSREQ    MSP, R0            \n"  // Update the MSP
      "MSRNE    PSP, R0            \n"  // Update the PSP
#endif
      "BX       LR                 \n");
}

// Switches from the active (killed) task to the kernel task
//
// Must be called from handler mode after the active task was killed.
// The context of the killed task is not saved, since its stack may be
// unusable (stack overflow, stacking fault, ...). The caller's frame on
// the main stack is discarded and the function never returns: it ends
// with an exception return into the kernel task.
__attribute__((naked, noreturn, no_stack_protector, used)) static void
systask_switch_to_kernel(void) {
  __asm__ volatile(
      "LDR     R0, =%[kernel_task] \n"
      "LDR     R1, =%[waiting_task]\n"
      "STR     R0, [R1]            \n"  // waiting_task = &kernel_task

      "LDR     R1, = 0xE000EF34    \n"  // FPU->FPCCR
      "LDR     R0, [R1]            \n"
      "BIC     R0, R0, #1          \n"  // Clear LSPACT to suppress later lazy
      "STR     R0, [R1]            \n"  // stacking to the killed task stack

      "MOV     R0, #0              \n"  // No context to save
      "MOV     R1, R0              \n"  //
      "MOV     R2, R0              \n"  //
      "B       systask_switch_context\n"
      :                                                        // No output
      : [kernel_task] "i"(&g_systask_scheduler.kernel_task),   // Input
        [waiting_task] "i"(&g_systask_scheduler.waiting_task)  // Input
      :                                                        // Clobber
  );
}

// Checks that the context of the active unprivileged task can be saved
// on its stack.
//
// `psp` is fully controlled by the task. The PendSV handler stores
// R4-R11 and S16-S31 below it with kernel privileges, so the whole area
// (including the exception frame above `psp`) must lie inside the task
// stack. If it does not, the task is killed and `false` is returned.
__attribute__((no_stack_protector, used)) static bool pendsv_check_psp(
    uint32_t psp, uint32_t exc_return) {
  systask_t* task = g_systask_scheduler.active_task;

  // Exception frame pushed by the CPU (with/without FP context)
  uint32_t frame_size = (exc_return & 0x10) == 0 ? 0x68 : 0x20;
  // R4-R11 and S16-S31 saved by the PendSV handler
  uint32_t save_size = 0x60;

  if (psp >= task->stack_base + save_size &&
      psp <= task->stack_end - frame_size) {
    return true;
  }

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_DEFAULT);
  static const char msg[] = "Invalid PSP";
  systask_exit_fatal(task, msg, sizeof(msg) - 1, NULL, 0, __LINE__);
  mpu_restore(mpu_mode);

  return false;
}

__attribute__((naked, no_stack_protector)) void PendSV_Handler(void) {
  __asm__ volatile(
      "LDR     R0, =%[active_task] \n"
      "LDR     R0, [R0]            \n"  // R0 =  active_task
      "LDR     R1, =%[waiting_task]\n"
      "LDR     R1, [R1]            \n"  // R1 =  waiting_task
      "CMP     R0, R1              \n"
      "BEQ     2f                  \n"  // No task switch needed

      "LDR     R0, [R0, #12]       \n"  // R0 =  active_task->killed
      "CMP     R0, #0              \n"
      "BNE     systask_switch_to_kernel\n"  // Killed => don't save context

      "TST      LR, #0x4           \n"  // Return stack (1=>PSP, 0=>MSP)
      "BEQ      1f                 \n"  // Kernel task => no check needed
      "MRS      R0, PSP            \n"  // `psp` argument
      "MOV      R1, LR             \n"  // `exc_return` argument
      "PUSH     {R4, LR}           \n"
      "BL       pendsv_check_psp   \n"  // Is there a space for the context?
      "POP      {R4, LR}           \n"
      "CMP      R0, #0             \n"
      "BEQ      systask_switch_to_kernel\n"  // Killed => don't save context
      "1:                          \n"

      // Save the current task context on its stack before switching

      "TST      LR, #0x4           \n"  // Return stack (1=>PSP, 0=>MSP)

#if defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__)
      "ITTEE    EQ                 \n"
      "MRSEQ    R0, MSP            \n"  // Get current SP
      "MRSEQ    R1, MSPLIM         \n"  // Get current SP Limit
      "MRSNE    R0, PSP            \n"
      "MRSNE    R1, PSPLIM         \n"
#else
      "ITE      EQ                 \n"
      "MRSEQ    R0, MSP            \n"  // Get current SP
      "MRSNE    R0, PSP            \n"
      "MOV      R1, #0             \n"  // (fake SPLIM)
#endif
      "IT       EQ                 \n"  // If using main stack:
      "SUBEQ    SP, SP, #0x60      \n"  // reserve space for R4-11 and S16-S31

      "MOV      R2, LR             \n"  // Get current EXC_RETURN

      "STMDB    R0!, {R4-R11}      \n"  // Save R4-R11 to SP Frame Stack
      "TST      LR, #0x10          \n"  // Check EXC_RETURN.Ftype bit to see if
                                        // the current thread has a FP context
      "IT       EQ                 \n"
      "VSTMDBEQ R0!, {S16-S31}     \n"  // If so, save S16-S31 FP addition
                                        // context, that will also trigger lazy
                                        // fp context preservation of S0-S15
      "B        systask_switch_context\n"

      "2:                          \n"
      "BX       LR                 \n"
      :                                                        // No output
      : [active_task] "i"(&g_systask_scheduler.active_task),   // Input
        [waiting_task] "i"(&g_systask_scheduler.waiting_task)  // Input
      :                                                        // Clobber
  );
}

#define systask_fatal_error(task, message)                       \
  do {                                                           \
    const char* filename = __FILE_NAME__;                        \
    systask_exit_fatal(task, message, strlen(message), filename, \
                       strlen(filename), __LINE__);              \
  } while (0)

__attribute__((no_stack_protector,
               used)) static void svc_handler(uint32_t* stack, uint32_t r4,
                                              uint32_t r5, uint32_t r6) {
  IRQ_LOG_ENTER();

  systask_scheduler_t* scheduler = &g_systask_scheduler;
  systask_t* task = systask_active();

#ifdef USE_APPLETS
  // Force the lazy FP state preservation of the calling task now. If its
  // exception frame is invalid, the fault is taken here and not later in
  // the middle of the syscall processing, which could not be abandoned.
  __asm__ volatile("vmov.f32 s0, s0");

  if (task->killed) {
    // The calling task was killed by the fault above (or by a fault in
    // an interrupt handler preempting this one); the pending PendSV
    // switches to the kernel task.
    IRQ_LOG_EXIT();
    return;
  }
#endif

  uint8_t svc_number = ((uint8_t*)stack[6])[-2];
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_DEFAULT);

  switch (svc_number) {
    case SVC_SYSTASK_YIELD:
      if (task == &scheduler->kernel_task) {
        // Yield to the waiting task
        systask_yield();
      } else {
        systask_fatal_error(task, "Illegal SVC number");
      }
      break;
#ifdef USE_APPLETS
    case SVC_SYSCALL:
      uint32_t args[6] = {stack[0], stack[1], stack[2], stack[3], r4, r5};
      if ((r6 & SYSCALL_THREAD_MODE) != 0) {
        syscall_ipc_enqueue(args, r6);
      } else {
        syscall_handler(args, r6, task->applet);
        stack[0] = args[0];
        stack[1] = args[1];
      }
      break;
#endif
    default:
      // Unknown SVC number, kill the current task
      systask_fatal_error(task, "Illegal SVC number");
      break;
  }

  mpu_restore(mpu_mode);

  IRQ_LOG_EXIT();
}

__attribute((naked, no_stack_protector)) void SVC_Handler(void) {
  __asm__ volatile(
      "TST      LR, #0x4            \n"  // Return stack (1=>PSP, 0=>MSP)
      "ITE      EQ                  \n"
      "MRSEQ    R0, MSP             \n"  // `stack` argument
      "MRSNE    R0, PSP             \n"
      "TST      LR, #0x20           \n"
      "IT       EQ                  \n"
      "ADDEQ    R0, R0, #0x40       \n"
      "MOV      R1, R4              \n"  // 'r4' argument
      "MOV      R2, R5              \n"  // 'r5' argument
      "MOV      R3, R6              \n"  // 'r6' argument
      "PUSH     {R3, LR}            \n"  // Save EXC_RETURN (R3 is padding)
      "BL       svc_handler         \n"
      "POP      {R3, PC}            \n"  // Return from the exception
  );
}

#endif  // USE_APPLETS

__attribute__((naked, no_stack_protector)) void HardFault_Handler(void) {
  // A HardFault may also be caused by exception escalation.
  // If the fault comes from a privileged context (MSP), we set the stack
  // pointer to the end of the stack to ensure we have enough space to
  // handle the exception. If the fault comes from an unprivileged task
  // (PSP), the MSP still holds the suspended kernel task context and
  // must be left intact.

  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "TST      LR, #0x4              \n"  // Return stack (1=>PSP, 0=>MSP)
      "ITT      EQ                    \n"
      "LDREQ    R2, =%[estack]        \n"  // Reset main stack
      "MSREQ    MSP, R2               \n"  // (privileged context only)
      "B        systask_exit_fault    \n"  // Exit task with fault
      :
      : [estack] "i"(&_stack_section_end)
      :);
}

__attribute__((naked, no_stack_protector)) void MemManage_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
#if !(defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__))
      "TST      LR, #0x4              \n"  // Return stack (1=>PSP, 0=>MSP)
      "BNE      1f                    \n"  // Skip stack ptr checking for PSP
      "LDR      R2, =%[sstack]        \n"
      "CMP      R0, R2                \n"  // Check if MSP is below the stack
      "ITT      LO                    \n"  // base
      "LDRLO    R2, =%[estack]        \n"
      "MSRLO    MSP, R2               \n"  // Reset MSP
      "1:                             \n"
#endif
      "B        systask_exit_fault    \n"  // Exit task with fault
      :
      : [estack] "i"(&_stack_section_end), [sstack] "i"(
                                               (uint32_t)&_stack_section_start +
                                               256)
      :);
}

__attribute__((naked, no_stack_protector)) void BusFault_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "B        systask_exit_fault    \n"  // Exit task with fault
  );
}

__attribute__((naked, no_stack_protector)) void UsageFault_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "TST      LR, #0x4              \n"  // Return stack (1=>PSP, 0=>MSP)
      "BNE      systask_exit_fault    \n"  // Exit task with fault

#if defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__)
      "LDR      R2, =0xE000ED28       \n"  // SCB->CFSR
      "LDR      R2, [R2]              \n"
      "TST      R2, #0x100000         \n"  // STKOF bit set?
      "ITT      NE                    \n"
      "LDRNE    R2, =%[estack]        \n"  // Reset main stack in case of stack
      "MSRNE    MSP, R2               \n"  // overflow
#endif
      "B        systask_exit_fault    \n"  // Exit task with fault
      :
      : [estack] "i"(&_stack_section_end)
      :);
}

#if defined(__ARM_ARCH_8M_MAIN__) || defined(__ARM_ARCH_8M_BASE__)
__attribute__((naked, no_stack_protector)) void SecureFault_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "B        systask_exit_fault    \n"  // Exit task with fault
  );
}
#endif

#if defined(STM32U5) || defined(STM32H5)
__attribute__((naked, no_stack_protector)) void GTZC_IRQHandler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "B        systask_exit_fault    \n"  // Exit task with fault
  );
}
#endif

__attribute__((no_stack_protector,
               used)) static void nmi_handler(uint32_t msp,
                                              uint32_t exc_return) {
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_DEFAULT);
#if defined(STM32U5)
  if ((RCC->CIFR & RCC_CIFR_CSSF) != 0) {
    RCC->CICR = RCC_CICR_CSSC;
#elif defined(STM32H5)
  if ((RCC->CIFR & RCC_CIFR_HSECSSF) != 0) {
    RCC->CICR = RCC_CICR_HSECSSC;
#else
  if ((RCC->CIR & RCC_CIR_CSSF) != 0) {
    RCC->CIR = RCC_CIR_CSSC;
#endif
    // Clock Security System triggered NMI
    systask_exit_fault_ex(msp, exc_return, true);
  }
#ifdef STM32U5
  else if (FLASH->ECCR & FLASH_ECCR_ECCD_Msk) {
    // FLASH ECC double error
    uint32_t addr = FLASH->ECCR & FLASH_ECCR_ADDR_ECC_Msk;
    uint32_t bankid =
        (FLASH->ECCR & FLASH_ECCR_BK_ECC_Msk) >> FLASH_ECCR_BK_ECC_Pos;
#if defined(BOARDLOADER)
    // In boardloader, this is a fatal error only if the address
    // is in the bootloader code region.
    if (bankid == 0 && addr >= BOARDLOADER_START &&
        addr < BOARDLOADER_START + BOARDLOADER_MAXSIZE) {
      systask_exit_fault_ex(msp, exc_return, true);
    }
#elif defined(BOOTLOADER)
    // In bootloader, this is a fatal error only if the address
    // is in the bootloader code region.
    if (bankid == 0 && addr >= BOOTLOADER_START &&
        addr < BOOTLOADER_START + BOOTLOADER_MAXSIZE) {
      systask_exit_fault_ex(msp, exc_return, true);
    }
#else
    (void)addr;
    (void)bankid;
    // In application/prodtest this is a fatal error
    systask_exit_fault_ex(msp, exc_return, true);
#endif
  }
#elif defined(STM32H5)
  else if (FLASH->ECCDETR & FLASH_ECCR_ECCD) {
    // FLASH ECC double error, ADDR_ECC is a 128-bit word index in the bank
    ICACHE->CR |= ICACHE_CR_CACHEINV;
    uint32_t eccr = FLASH->ECCDETR;
    FLASH->ECCDETR = FLASH_ECCR_ECCD;
    uint32_t addr = FLASH_BASE_S + ((eccr & FLASH_ECCR_ADDR_ECC) << 4);
    bool bank1_user =
        (eccr & (FLASH_ECCR_BK_ECC | FLASH_ECCR_OBK_ECC | FLASH_ECCR_DATA_ECC |
                 FLASH_ECCR_SYSF_ECC | FLASH_ECCR_OTP_ECC)) == 0;
#if defined(BOARDLOADER)
    if (bank1_user && addr >= BOARDLOADER_START &&
        addr < BOARDLOADER_START + BOARDLOADER_MAXSIZE) {
      systask_exit_fault_ex(msp, exc_return, true);
    }
#elif defined(BOOTLOADER)
    if (bank1_user && addr >= BOOTLOADER_START &&
        addr < BOOTLOADER_START + BOOTLOADER_MAXSIZE) {
      systask_exit_fault_ex(msp, exc_return, true);
    }
#else
    (void)addr;
    (void)bank1_user;
    systask_exit_fault_ex(msp, exc_return, true);
#endif
  }
#endif

  mpu_restore(mpu_mode);
}

__attribute__((naked, no_stack_protector)) void NMI_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "B        nmi_handler           \n"  // nmi_handler in C
  );
}

__attribute__((naked, no_stack_protector)) void DebugMon_Handler(void) {
  __asm__ volatile(
      "MRS      R0, MSP               \n"  // R0 = MSP
      "MOV      R1, LR                \n"  // R1 = EXC_RETURN code
      "B        systask_exit_fault    \n"  // Exit task with fault
  );
}

void Default_IRQHandler(void) {
  mpu_reconfig(MPU_MODE_DEFAULT);
  error_shutdown("Unhandled IRQ");
}

#endif  // KERNEL_MODE
