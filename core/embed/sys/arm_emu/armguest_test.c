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

// Unit tests of `armguest`, run from src/arm_emu_tests.rs

#include <trezor_rtl.h>

#include <sys/applet.h>
#include <sys/armguest.h>
#include <sys/systask.h>

#include <elf.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define PAGE_SIZE 0x1000u
#define GUEST_CODE 0x10000000u
#define GUEST_DATA 0x30000000u

#define WATCHDOG_MS 100
// Syscall of the test programs: sleeps, then yields if r0 is set
#define SYSCALL_TEST_SLEEP 0x80
#define SLEEP_MS 25

// Stub of the emulator kernel's handler (arm_emu_syscall.c)
bool arm_syscall_handler(armguest_t* g, uint32_t number, uint32_t* args) {
  if (number != SYSCALL_TEST_SLEEP) {
    return false;
  }
  usleep(SLEEP_MS * 1000);
  if (args[0] != 0) {
    armguest_watchdog_kick(g);
  }
  return true;
}

static applet_t g_applet;

// Guest with `code` (Thumb) at GUEST_CODE and a stack page at GUEST_DATA
static armguest_t* guest_create(const uint16_t* code, size_t count) {
  systask_scheduler_init(NULL);
  applet_privileges_t privileges = {0};
  applet_init(&g_applet, &privileges, NULL);

  armguest_t* g = armguest_create(&g_applet);
  if (g == NULL) {
    return NULL;
  }
  uint16_t* text = armguest_map(g, GUEST_CODE, PAGE_SIZE, false);
  if (text == NULL || armguest_map(g, GUEST_DATA, PAGE_SIZE, true) == NULL) {
    armguest_destroy(g);
    return NULL;
  }
  memcpy(text, code, count * sizeof(uint16_t));
  return g;
}

typedef struct {
  armguest_t* g;
  uint32_t sp;
  uint32_t r0, r1;
} run_t;

static uintptr_t run_guest(uintptr_t arg1, uintptr_t arg2, uintptr_t arg3) {
  UNUSED(arg2);
  UNUSED(arg3);
  run_t* run = (run_t*)arg1;
  return armguest_call(run->g, GUEST_CODE, run->sp, run->r0, run->r1, 0);
}

// Runs the guest's code on the stack `sp` in a task until the task terminates
static const systask_postmortem_t* guest_run_sp(armguest_t* g, uint32_t sp,
                                                uint32_t r0, uint32_t r1) {
  static run_t run;
  run = (run_t){g, sp, r0, r1};
  if (!systask_init(&g_applet.task, 0, 0, 0, &g_applet) ||
      !systask_push_call(&g_applet.task, run_guest, (uintptr_t)&run, 0, 0)) {
    return NULL;
  }
  systask_yield_to(&g_applet.task);
  return &g_applet.task.pminfo;
}

// Runs the guest's code on its stack page in a task until the task terminates
static const systask_postmortem_t* guest_run(armguest_t* g, uint32_t r0,
                                             uint32_t r1) {
  return guest_run_sp(g, GUEST_DATA + PAGE_SIZE, r0, r1);
}

static bool killed_by_watchdog(const systask_postmortem_t* pminfo) {
  return pminfo != NULL && pminfo->reason == TASK_TERM_REASON_FATAL &&
         strcmp(pminfo->fatal.expr, "watchdog timeout") == 0;
}

// --------------------------------------------------------------------------
// Watchdog
// --------------------------------------------------------------------------

bool armguest_test_watchdog_stops_loop(void) {
  static const uint16_t code[] = {
      0xE7FE,  // b .
  };
  armguest_t* g = guest_create(code, ARRAY_LENGTH(code));
  bool ok = g != NULL && armguest_enable_watchdog(g, WATCHDOG_MS) &&
            killed_by_watchdog(guest_run(g, 0, 0));
  armguest_destroy(g);
  return ok;
}

// Makes 10 sleeping syscalls (yielding if `r0` is set) and returns `r0`
static const uint16_t g_sleep_loop[] = {
    0x250A,                       // movs r5, #10
    0x2600 | SYSCALL_TEST_SLEEP,  // loop: movs r6, #SYSCALL_TEST_SLEEP
    0xDF00,                       // svc #0
    0x3D01,                       // subs r5, #1
    0xD1FB,                       // bne loop
    0x4770,                       // bx lr
};

bool armguest_test_watchdog_yielding(void) {
  armguest_t* g = guest_create(g_sleep_loop, ARRAY_LENGTH(g_sleep_loop));
  bool ok = g != NULL && armguest_enable_watchdog(g, WATCHDOG_MS);
  const systask_postmortem_t* pminfo = ok ? guest_run(g, 1, 0) : NULL;
  // Ran longer than the timeout, but yielded in between
  ok = pminfo != NULL && pminfo->reason == TASK_TERM_REASON_EXIT &&
       pminfo->exit.code == 1;
  armguest_destroy(g);
  return ok;
}

bool armguest_test_watchdog_not_yielding(void) {
  armguest_t* g = guest_create(g_sleep_loop, ARRAY_LENGTH(g_sleep_loop));
  // Time in syscalls counts unless the guest yields, as on hardware
  bool ok = g != NULL && armguest_enable_watchdog(g, WATCHDOG_MS) &&
            killed_by_watchdog(guest_run(g, 0, 0));
  armguest_destroy(g);
  return ok;
}

// --------------------------------------------------------------------------
// Stack
// --------------------------------------------------------------------------

bool armguest_test_stack_aligned(void) {
  static const uint16_t code[] = {
      0x4668,  // mov r0, sp
      0x4770,  // bx lr
  };
  armguest_t* g = guest_create(code, ARRAY_LENGTH(code));
  // Started 4 bytes below the top, it runs 8 bytes below it
  const systask_postmortem_t* pminfo =
      g != NULL ? guest_run_sp(g, GUEST_DATA + PAGE_SIZE - 4, 0, 0) : NULL;
  bool ok = pminfo != NULL && pminfo->reason == TASK_TERM_REASON_EXIT &&
            (uint32_t)pminfo->exit.code == GUEST_DATA + PAGE_SIZE - 8;
  armguest_destroy(g);
  return ok;
}

// --------------------------------------------------------------------------
// Host memory
// --------------------------------------------------------------------------

static uint32_t g_host_page[PAGE_SIZE / sizeof(uint32_t)]
    __attribute__((aligned(PAGE_SIZE)));

// Stores `r0` at the guest address `r1`
static const uint16_t g_store[] = {
    0x6008,  // str r0, [r1]
    0x4770,  // bx lr
};

static const systask_postmortem_t* run_store(bool writable) {
  memset(g_host_page, 0, sizeof(g_host_page));
  armguest_t* g = guest_create(g_store, ARRAY_LENGTH(g_store));
  uint32_t addr =
      g != NULL ? armguest_expose(g, g_host_page, sizeof(uint32_t), writable)
                : 0;
  const systask_postmortem_t* pminfo =
      addr != 0 ? guest_run(g, 0x12345678, addr) : NULL;
  armguest_destroy(g);
  return pminfo;
}

bool armguest_test_expose_read_only(void) {
  const systask_postmortem_t* pminfo = run_store(false);
  return pminfo != NULL && pminfo->reason == TASK_TERM_REASON_FATAL &&
         g_host_page[0] == 0;
}

bool armguest_test_expose_writable(void) {
  const systask_postmortem_t* pminfo = run_store(true);
  return pminfo != NULL && pminfo->reason == TASK_TERM_REASON_EXIT &&
         g_host_page[0] == 0x12345678;
}

bool armguest_test_h2g(void) {
  static const uint16_t code[] = {
      0x4770,  // bx lr
  };
  armguest_t* g = guest_create(code, ARRAY_LENGTH(code));
  const uint8_t* stack =
      g != NULL ? armguest_g2h(g, GUEST_DATA, PAGE_SIZE, false) : NULL;
  bool ok = stack != NULL &&
            armguest_h2g(g, stack + 8, sizeof(uint32_t)) == GUEST_DATA + 8 &&
            // Host memory outside the guest is not mapped
            armguest_h2g(g, g_host_page, sizeof(uint32_t)) == 0;
  armguest_destroy(g);
  return ok;
}

// --------------------------------------------------------------------------
// Execute-never
// --------------------------------------------------------------------------

// Jumps to the guest address `r1`
static const uint16_t g_jump[] = {
    0x4708,  // bx r1
    0x4770,  // bx lr
};
#define BX_LR 0x4770

static bool fetch_faulted(const systask_postmortem_t* pminfo) {
  return pminfo != NULL && pminfo->reason == TASK_TERM_REASON_FATAL &&
         strncmp(pminfo->fatal.expr, "invalid memory access", 21) == 0;
}

bool armguest_test_code_executable(void) {
  armguest_t* g = guest_create(g_jump, ARRAY_LENGTH(g_jump));
  // To the `bx lr` after the jump
  const systask_postmortem_t* pminfo =
      g != NULL ? guest_run(g, 0, (GUEST_CODE + 2) | 1) : NULL;
  bool ok = pminfo != NULL && pminfo->reason == TASK_TERM_REASON_EXIT;
  armguest_destroy(g);
  return ok;
}

bool armguest_test_data_execute_never(void) {
  armguest_t* g = guest_create(g_jump, ARRAY_LENGTH(g_jump));
  uint16_t* data =
      g != NULL ? armguest_g2h(g, GUEST_DATA, sizeof(uint16_t), true) : NULL;
  if (data != NULL) {
    *data = BX_LR;
  }
  bool ok = data != NULL && fetch_faulted(guest_run(g, 0, GUEST_DATA | 1));
  armguest_destroy(g);
  return ok;
}

bool armguest_test_expose_execute_never(void) {
  memset(g_host_page, 0, sizeof(g_host_page));
  *(uint16_t*)g_host_page = BX_LR;
  armguest_t* g = guest_create(g_jump, ARRAY_LENGTH(g_jump));
  uint32_t addr =
      g != NULL ? armguest_expose(g, g_host_page, sizeof(uint16_t), false) : 0;
  bool ok = addr != 0 && fetch_faulted(guest_run(g, 0, addr | 1));
  armguest_destroy(g);
  return ok;
}

bool armguest_test_is_code(void) {
  armguest_t* g = guest_create(g_jump, ARRAY_LENGTH(g_jump));
  uint32_t exposed =
      g != NULL ? armguest_expose(g, g_host_page, sizeof(uint32_t), false) : 0;
  bool ok = exposed != 0 && armguest_is_code(g, GUEST_CODE) &&
            // A Thumb function pointer
            armguest_is_code(g, GUEST_CODE | 1) &&
            armguest_is_code(g, GUEST_CODE + PAGE_SIZE - 4) &&
            // Its 4 bytes reach past the code
            !armguest_is_code(g, GUEST_CODE + PAGE_SIZE - 2) &&
            !armguest_is_code(g, GUEST_DATA) && !armguest_is_code(g, exposed) &&
            !armguest_is_code(g, 0);
  armguest_destroy(g);
  return ok;
}

// --------------------------------------------------------------------------
// Coreapp ELF
// --------------------------------------------------------------------------

#define ELF_CODE 0x08000000u

// A coreapp ELF: its header in `.text`, loaded by one segment; the last
// section is unused (SHT_NULL)
typedef struct {
  Elf32_Ehdr ehdr;
  Elf32_Phdr phdr;
  Elf32_Shdr shdr[6];
  uint32_t header[6];
  char shstrtab[36];
  Elf32_Sym symtab[2];
  char strtab[16];
} test_elf_t;

static void elf_init(test_elf_t* elf) {
  memset(elf, 0, sizeof(*elf));
  memcpy(elf->ehdr.e_ident, ELFMAG, SELFMAG);
  elf->ehdr.e_ident[EI_CLASS] = ELFCLASS32;
  elf->ehdr.e_ident[EI_DATA] = ELFDATA2LSB;
  elf->ehdr.e_ident[EI_VERSION] = EV_CURRENT;
  elf->ehdr.e_type = ET_EXEC;
  elf->ehdr.e_machine = EM_ARM;
  elf->ehdr.e_version = EV_CURRENT;
  elf->ehdr.e_phoff = offsetof(test_elf_t, phdr);
  elf->ehdr.e_shoff = offsetof(test_elf_t, shdr);
  elf->ehdr.e_ehsize = sizeof(Elf32_Ehdr);
  elf->ehdr.e_phentsize = sizeof(Elf32_Phdr);
  elf->ehdr.e_phnum = 1;
  elf->ehdr.e_shentsize = sizeof(Elf32_Shdr);
  elf->ehdr.e_shnum = ARRAY_LENGTH(elf->shdr);
  elf->ehdr.e_shstrndx = 2;

  elf->phdr = (Elf32_Phdr){
      .p_type = PT_LOAD,
      .p_offset = offsetof(test_elf_t, header),
      .p_vaddr = ELF_CODE,
      .p_paddr = ELF_CODE,
      .p_filesz = sizeof(elf->header),
      .p_memsz = sizeof(elf->header),
      .p_flags = PF_R | PF_X,
  };

  memcpy(elf->shstrtab, "\0.text\0.shstrtab\0.symtab\0.strtab", 33);
  memcpy(elf->strtab, "\0coreapp_header", 16);
  elf->shdr[1] = (Elf32_Shdr){
      .sh_name = 1,
      .sh_type = SHT_PROGBITS,
      .sh_flags = SHF_ALLOC | SHF_EXECINSTR,
      .sh_addr = ELF_CODE,
      .sh_offset = offsetof(test_elf_t, header),
      .sh_size = sizeof(elf->header),
  };
  elf->shdr[2] = (Elf32_Shdr){
      .sh_name = 7,
      .sh_type = SHT_STRTAB,
      .sh_offset = offsetof(test_elf_t, shstrtab),
      .sh_size = sizeof(elf->shstrtab),
  };
  elf->shdr[3] = (Elf32_Shdr){
      .sh_name = 17,
      .sh_type = SHT_SYMTAB,
      .sh_offset = offsetof(test_elf_t, symtab),
      .sh_size = sizeof(elf->symtab),
      .sh_link = 4,
      .sh_entsize = sizeof(Elf32_Sym),
  };
  elf->shdr[4] = (Elf32_Shdr){
      .sh_name = 25,
      .sh_type = SHT_STRTAB,
      .sh_offset = offsetof(test_elf_t, strtab),
      .sh_size = sizeof(elf->strtab),
  };
  elf->symtab[1] = (Elf32_Sym){
      .st_name = 1,
      .st_value = ELF_CODE,
      .st_size = sizeof(elf->header),
      .st_info = ELF32_ST_INFO(STB_GLOBAL, STT_OBJECT),
      .st_shndx = 1,
  };
  for (size_t i = 0; i < ARRAY_LENGTH(elf->header); i++) {
    elf->header[i] = ELF_CODE + 0x100 * (i + 1);
  }
}

// Loads `elf` as the coreapp (`full`) into a new guest
static ts_t elf_load(const test_elf_t* elf, armguest_coreapp_t* info) {
  const char* tmp = getenv("TMPDIR");
  char path[PATH_MAX];
  snprintf(path, sizeof(path), "%s/armguest_test_XXXXXX",
           tmp != NULL ? tmp : "/tmp");
  int fd = mkstemp(path);
  if (fd < 0) {
    return TS_EIO;
  }
  bool written = write(fd, elf, sizeof(*elf)) == (ssize_t)sizeof(*elf);
  close(fd);

  ts_t status = TS_EIO;
  armguest_t* g = written ? armguest_create(&g_applet) : NULL;
  if (g != NULL) {
    setenv("TREZOR_ARM_COREAPP", path, 1);
    status = armguest_load_coreapp(g, true, info);
    unsetenv("TREZOR_ARM_COREAPP");
    armguest_destroy(g);
  }
  unlink(path);
  return status;
}

bool armguest_test_elf_valid(void) {
  test_elf_t elf;
  elf_init(&elf);
  armguest_coreapp_t info = {0};
  bool ok = ts_ok(elf_load(&elf, &info)) && info.startup == elf.header[0] &&
            info.app_entry == elf.header[5] && info.image != NULL &&
            info.image_addr == ELF_CODE &&
            info.image_size == sizeof(elf.header) &&
            memcmp(info.image, elf.header, sizeof(elf.header)) == 0;
  free(info.image);
  return ok;
}

bool armguest_test_elf_segment_out_of_file(void) {
  test_elf_t elf;
  elf_init(&elf);
  elf.phdr.p_filesz = 0x100000;
  armguest_coreapp_t info = {0};
  ts_t status = elf_load(&elf, &info);
  free(info.image);
  return ts_eq(status, TS_EBADMSG);
}

bool armguest_test_elf_address_wraps(void) {
  test_elf_t elf;
  elf_init(&elf);
  // RAM (.bss) up to past the end of the address space
  elf.shdr[5] = (Elf32_Shdr){
      .sh_type = SHT_NOBITS,
      .sh_flags = SHF_ALLOC | SHF_WRITE,
      .sh_addr = UINT32_MAX - 0x7FF,
      .sh_size = 0x1800,
  };
  armguest_coreapp_t info = {0};
  ts_t status = elf_load(&elf, &info);
  free(info.image);
  return ts_eq(status, TS_EBADMSG);
}
