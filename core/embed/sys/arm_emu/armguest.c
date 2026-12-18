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

#include <trezor_rtl.h>

#include <sys/armguest.h>
#include <sys/logging.h>
#include <sys/syscall.h>
#include <sys/syscall_numbers.h>
#include <sys/systask.h>
#include <sys/systick.h>

#include <elf.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include <unicorn/unicorn.h>

LOG_DECLARE(armguest)

#define PAGE_SIZE 0x1000u
#define MAX_REGIONS 32

// Return address of guest calls; emulation stops when the PC reaches it
#define GUEST_EXIT 0x0F000000u
// Guest addresses of host memory exposed with `armguest_expose()`
#define GUEST_WINDOW 0x60000000u
#define GUEST_WINDOW_END 0xA0000000u
// Flash addresses lie below the SRAM regions of the Armv8-M memory map
#define GUEST_SRAM 0x20000000u
// End of the guest addresses an image may use (rounding up to pages must not
// wrap)
#define GUEST_IMAGE_END (UINT32_MAX - PAGE_SIZE + 1)

// How often the watchdog thread checks the guest
#define WATCHDOG_PERIOD_MS 10

// Unicorn interrupt number of `svc` (QEMU's EXCP_SWI)
#define UC_INTR_SWI 2

typedef struct {
  uint32_t guest;  // guest address (page aligned)
  uint32_t size;   // size (page multiple)
  uint8_t* host;   // backing memory
  bool owned;      // allocated by the guest (freed with it)
  bool writable;
  bool executable;
} region_t;

struct armguest {
  uc_engine* uc;
  applet_t* applet;

  region_t regions[MAX_REGIONS];
  size_t region_count;
  // Next free guest address for exposed host memory
  uint32_t window_next;

  // Nesting depth of `armguest_call()`
  int depth;
  // Set when a callback returned with `SYSCALL_RETURN_FROM_CALLBACK`
  bool callback_done;
  uint32_t callback_result;
  // Set when the guest faulted
  char fault[128];

  // Watchdog (see `armguest_enable_watchdog()`), set up before the guest runs
  bool wd_enabled;
  pthread_t wd_thread;
  // Guards the fields below
  pthread_mutex_t wd_lock;
  pthread_cond_t wd_cv;
  bool wd_quit;
  // Set by the watchdog thread when the guest ran too long
  bool wd_expired;
  uint32_t wd_timeout;
  ticks_t wd_deadline;
  // Nonzero while host code runs for the guest (syscalls) or it does not run
  int wd_paused;
};

static uint32_t align_up(uint32_t value, uint32_t align) {
  return (value + align - 1) & ~(align - 1);
}

static uint32_t reg(uc_engine* uc, int r) {
  uint32_t value = 0;
  uc_reg_read(uc, r, &value);
  return value;
}

static void fault(armguest_t* g, const char* message) {
  if (g->fault[0] == '\0') {
    snprintf(g->fault, sizeof(g->fault), "%s", message);
  }
  uc_emu_stop(g->uc);
}

// --------------------------------------------------------------------------
// Memory
// --------------------------------------------------------------------------

static region_t* add_region(armguest_t* g, uint32_t guest, uint32_t size,
                            uint8_t* host, bool owned, uint32_t perms) {
  if (g->region_count >= MAX_REGIONS) {
    return NULL;
  }
  if (uc_mem_map_ptr(g->uc, guest, size, perms, host) != UC_ERR_OK) {
    return NULL;
  }
  region_t* r = &g->regions[g->region_count++];
  *r = (region_t){.guest = guest,
                  .size = size,
                  .host = host,
                  .owned = owned,
                  .writable = (perms & UC_PROT_WRITE) != 0,
                  .executable = (perms & UC_PROT_EXEC) != 0};
  return r;
}

void* armguest_map(armguest_t* g, uint32_t guest, uint32_t size,
                   bool writable) {
  uint8_t* host = aligned_alloc(PAGE_SIZE, size);
  if (host == NULL) {
    return NULL;
  }
  memset(host, 0, size);
  // As the device's MPU: RAM is execute-never, code is read-only
  uint32_t perms = UC_PROT_READ | (writable ? UC_PROT_WRITE : UC_PROT_EXEC);
  if (add_region(g, guest, size, host, true, perms) == NULL) {
    free(host);
    return NULL;
  }
  return host;
}

void* armguest_g2h(armguest_t* g, uint32_t guest, size_t size, bool write) {
  for (size_t i = 0; i < g->region_count; i++) {
    region_t* r = &g->regions[i];
    if (guest >= r->guest && guest - r->guest <= r->size &&
        size <= r->size - (guest - r->guest)) {
      if (write && !r->writable) {
        return NULL;
      }
      return r->host + (guest - r->guest);
    }
  }
  return NULL;
}

bool armguest_is_code(armguest_t* g, uint32_t guest) {
  for (size_t i = 0; i < g->region_count; i++) {
    region_t* r = &g->regions[i];
    if (r->executable && guest >= r->guest && r->size >= 4 &&
        guest - r->guest <= r->size - 4) {
      return true;
    }
  }
  return false;
}

// Guest address of host memory in a region (a writable one if `writable`)
static uint32_t find_host(armguest_t* g, const void* host, size_t size,
                          bool writable) {
  const uint8_t* p = host;
  for (size_t i = 0; i < g->region_count; i++) {
    region_t* r = &g->regions[i];
    if ((r->writable || !writable) && p >= r->host && size <= r->size &&
        (size_t)(p - r->host) <= r->size - size) {
      return r->guest + (uint32_t)(p - r->host);
    }
  }
  return 0;
}

uint32_t armguest_h2g(armguest_t* g, const void* host, size_t size) {
  return find_host(g, host, size, false);
}

uint32_t armguest_expose(armguest_t* g, const void* host, size_t size,
                         bool writable) {
  const uint8_t* p = host;

  // Already accessible, e.g. exposed by an earlier call
  uint32_t addr = find_host(g, host, size, writable);
  if (addr != 0) {
    return addr;
  }

  // Map the host pages holding the range into the guest window
  uintptr_t start = (uintptr_t)p & ~(uintptr_t)(PAGE_SIZE - 1);
  uintptr_t end =
      ((uintptr_t)p + size + PAGE_SIZE - 1) & ~(uintptr_t)(PAGE_SIZE - 1);
  if (end - start > GUEST_WINDOW_END - g->window_next) {
    return 0;
  }
  uint32_t guest = g->window_next;
  // Host memory is never executable
  uint32_t perms = UC_PROT_READ | (writable ? UC_PROT_WRITE : 0);
  if (add_region(g, guest, (uint32_t)(end - start), (uint8_t*)start, false,
                 perms) == NULL) {
    return 0;
  }
  g->window_next += (uint32_t)(end - start);
  return guest + (uint32_t)((uintptr_t)p - start);
}

// --------------------------------------------------------------------------
// Coreapp ELF image
// --------------------------------------------------------------------------

static ts_t read_file(const char* path, uint8_t** data, size_t* size) {
  TSH_DECLARE;
  FILE* f = fopen(path, "rb");
  TSH_CHECK(f != NULL, TS_ENOENT);
  TSH_CHECK(fseek(f, 0, SEEK_END) == 0, TS_EIO);
  long len = ftell(f);
  TSH_CHECK(len > 0, TS_EIO);
  TSH_CHECK(fseek(f, 0, SEEK_SET) == 0, TS_EIO);
  *data = malloc(len);
  TSH_CHECK(*data != NULL, TS_ENOMEM);
  TSH_CHECK(fread(*data, 1, len, f) == (size_t)len, TS_EIO);
  *size = len;
cleanup:
  if (f != NULL) {
    fclose(f);
  }
  TSH_RETURN;
}

static bool elf_range_ok(size_t elf_size, uint64_t offset, uint64_t size) {
  return offset <= elf_size && size <= elf_size - offset;
}

// Looks up a symbol's value in the ELF symbol table
static bool elf_find_symbol(const uint8_t* elf, size_t elf_size,
                            const char* name, uint32_t* value) {
  const Elf32_Ehdr* eh = (const Elf32_Ehdr*)elf;
  const Elf32_Shdr* sh = (const Elf32_Shdr*)(elf + eh->e_shoff);
  for (size_t i = 0; i < eh->e_shnum; i++) {
    if (sh[i].sh_type != SHT_SYMTAB || sh[i].sh_link >= eh->e_shnum) {
      continue;
    }
    const Elf32_Shdr* strtab = &sh[sh[i].sh_link];
    if (!elf_range_ok(elf_size, sh[i].sh_offset, sh[i].sh_size) ||
        !elf_range_ok(elf_size, strtab->sh_offset, strtab->sh_size)) {
      return false;
    }
    const Elf32_Sym* syms = (const Elf32_Sym*)(elf + sh[i].sh_offset);
    const char* strs = (const char*)(elf + strtab->sh_offset);
    size_t count = sh[i].sh_size / sizeof(Elf32_Sym);
    for (size_t j = 0; j < count; j++) {
      if (syms[j].st_name < strtab->sh_size &&
          strncmp(strs + syms[j].st_name, name,
                  strtab->sh_size - syms[j].st_name) == 0) {
        *value = syms[j].st_value;
        return true;
      }
    }
  }
  return false;
}

// Address range of an allocated section, clipped to what is mapped
typedef struct {
  uint32_t start, end;
  bool writable;
} range_t;

static bool section_range(const Elf32_Shdr* s, const char* name, bool full,
                          uint32_t code_start, range_t* range) {
  if ((s->sh_flags & SHF_ALLOC) == 0 || s->sh_size == 0) {
    return false;
  }
  uint32_t start = s->sh_addr;
  uint32_t end = s->sh_addr + s->sh_size;
  if (start < GUEST_SRAM) {
    // Code: only the coreapp, not the kernel linked in front of it
    start = MAX(start, code_start);
    if (start >= end) {
      return false;
    }
    *range = (range_t){start, end, false};
    return true;
  }
  // RAM: an extapp task may only access the coreapp's TLS
  if (!full && strcmp(name, ".tls") != 0) {
    return false;
  }
  *range = (range_t){start, end, true};
  return true;
}

// Flash range a segment is loaded from when it runs elsewhere (.data)
static bool lma_range(const Elf32_Phdr* p, bool full, uint32_t code_start,
                      range_t* range) {
  if (!full || p->p_type != PT_LOAD || p->p_filesz == 0 ||
      p->p_paddr == p->p_vaddr || p->p_paddr >= GUEST_SRAM ||
      p->p_paddr < code_start) {
    return false;
  }
  *range = (range_t){p->p_paddr, p->p_paddr + p->p_filesz, false};
  return true;
}

// Path of the ARM coreapp ELF: `TREZOR_ARM_COREAPP` (`emu.py` sets it), or
// the `arm-emu-coreapp.elf` xtask puts next to the emulator executable (Linux
// only)
static const char* coreapp_path(void) {
  const char* path = getenv("TREZOR_ARM_COREAPP");
  if (path != NULL) {
    return path;
  }
  static const char name[] = "arm-emu-coreapp.elf";
  static char buf[PATH_MAX];
  ssize_t len = readlink("/proc/self/exe", buf, sizeof(buf) - 1);
  if (len <= 0) {
    return NULL;
  }
  buf[len] = '\0';
  char* slash = strrchr(buf, '/');
  if (slash == NULL || (size_t)(slash + 1 - buf) + sizeof(name) > sizeof(buf)) {
    return NULL;
  }
  memcpy(slash + 1, name, sizeof(name));
  return buf;
}

ts_t armguest_load_coreapp(armguest_t* g, bool full, armguest_coreapp_t* info) {
  TSH_DECLARE;
  ts_t status;
  uint8_t* elf = NULL;
  size_t elf_size = 0;

  const char* path = coreapp_path();
  if (path == NULL) {
    LOG_ERR("cannot locate the ARM coreapp ELF: set TREZOR_ARM_COREAPP");
  }
  TSH_CHECK(path != NULL, TS_ENOENT);

  status = read_file(path, &elf, &elf_size);
  if (ts_error(status)) {
    LOG_ERR(
        "cannot read ARM coreapp ELF %s (built with the emulator by "
        "`xtask build firmware --emulator --arm-emu`, or set "
        "TREZOR_ARM_COREAPP)",
        path);
  }
  TSH_CHECK_OK(status);

  const Elf32_Ehdr* eh = (const Elf32_Ehdr*)elf;
  TSH_CHECK(elf_size >= sizeof(Elf32_Ehdr), TS_EBADMSG);
  TSH_CHECK(memcmp(eh->e_ident, ELFMAG, SELFMAG) == 0, TS_EBADMSG);
  TSH_CHECK(eh->e_ident[EI_CLASS] == ELFCLASS32, TS_EBADMSG);
  TSH_CHECK(eh->e_machine == EM_ARM, TS_EBADMSG);
  TSH_CHECK(elf_range_ok(elf_size, eh->e_shoff,
                         (uint64_t)eh->e_shnum * sizeof(Elf32_Shdr)),
            TS_EBADMSG);
  TSH_CHECK(eh->e_shstrndx < eh->e_shnum, TS_EBADMSG);

  const Elf32_Shdr* sh = (const Elf32_Shdr*)(elf + eh->e_shoff);
  const Elf32_Shdr* shstr = &sh[eh->e_shstrndx];
  TSH_CHECK(elf_range_ok(elf_size, shstr->sh_offset, shstr->sh_size),
            TS_EBADMSG);
  const char* names = (const char*)(elf + shstr->sh_offset);

  // The coreapp starts with its header, right after the kernel
  uint32_t header_addr = 0;
  TSH_CHECK(elf_find_symbol(elf, elf_size, "coreapp_header", &header_addr),
            TS_EBADMSG);

  // Initialized data (.data) is also stored in flash, at its load address,
  // from where the coreapp's startup code copies it
  TSH_CHECK(elf_range_ok(elf_size, eh->e_phoff,
                         (uint64_t)eh->e_phnum * sizeof(Elf32_Phdr)),
            TS_EBADMSG);
  const Elf32_Phdr* ph = (const Elf32_Phdr*)(elf + eh->e_phoff);

  // Address ranges must not wrap, segments must lie within the file
  for (size_t i = 0; i < eh->e_shnum; i++) {
    TSH_CHECK((sh[i].sh_flags & SHF_ALLOC) == 0 ||
                  (uint64_t)sh[i].sh_addr + sh[i].sh_size <= GUEST_IMAGE_END,
              TS_EBADMSG);
  }
  for (size_t i = 0; i < eh->e_phnum; i++) {
    TSH_CHECK(
        ph[i].p_type != PT_LOAD ||
            ((uint64_t)ph[i].p_paddr + ph[i].p_filesz <= GUEST_IMAGE_END &&
             elf_range_ok(elf_size, ph[i].p_offset, ph[i].p_filesz)),
        TS_EBADMSG);
  }

  // Page ranges of the mapped sections and load addresses
  range_t ranges[2 * MAX_REGIONS];
  size_t count = 0;
  for (size_t i = 0; i < eh->e_shnum + eh->e_phnum; i++) {
    range_t r;
    if (i < eh->e_shnum) {
      TSH_CHECK(sh[i].sh_name < shstr->sh_size, TS_EBADMSG);
      if (!section_range(&sh[i], names + sh[i].sh_name, full, header_addr,
                         &r)) {
        continue;
      }
    } else if (!lma_range(&ph[i - eh->e_shnum], full, header_addr, &r)) {
      continue;
    }
    TSH_CHECK(count < ARRAY_LENGTH(ranges), TS_EBADMSG);
    r.start &= ~(PAGE_SIZE - 1);
    r.end = align_up(r.end, PAGE_SIZE);
    // Insertion sort by start address
    size_t j = count++;
    for (; j > 0 && ranges[j - 1].start > r.start; j--) {
      ranges[j] = ranges[j - 1];
    }
    ranges[j] = r;
  }

  // Merge ranges sharing pages (code and RAM never do)
  size_t merged = 0;
  for (size_t j = 0; j < count; j++) {
    if (merged > 0 && ranges[j].start <= ranges[merged - 1].end) {
      ranges[merged - 1].end = MAX(ranges[merged - 1].end, ranges[j].end);
      ranges[merged - 1].writable |= ranges[j].writable;
    } else {
      ranges[merged++] = ranges[j];
    }
  }
  count = merged;
  TSH_CHECK(count <= MAX_REGIONS / 2, TS_EBADMSG);

  for (size_t j = 0; j < count; j++) {
    TSH_CHECK(armguest_map(g, ranges[j].start, ranges[j].end - ranges[j].start,
                           ranges[j].writable) != NULL,
              TS_ENOMEM);
  }

  // Copy the section contents (the rest stays zeroed: .bss)
  for (size_t i = 0; i < eh->e_shnum; i++) {
    range_t r;
    if (sh[i].sh_type != SHT_PROGBITS ||
        !section_range(&sh[i], names + sh[i].sh_name, full, header_addr, &r)) {
      continue;
    }
    uint32_t offset = r.start - sh[i].sh_addr;
    TSH_CHECK(elf_range_ok(elf_size, (uint64_t)sh[i].sh_offset + offset,
                           r.end - r.start),
              TS_EBADMSG);
    void* dst = armguest_g2h(g, r.start, r.end - r.start, false);
    TSH_CHECK(dst != NULL, TS_EBADMSG);
    memcpy(dst, elf + sh[i].sh_offset + offset, r.end - r.start);
  }

  for (size_t i = 0; i < eh->e_phnum; i++) {
    range_t r;
    if (!lma_range(&ph[i], full, header_addr, &r)) {
      continue;
    }
    void* dst = armguest_g2h(g, r.start, r.end - r.start, false);
    TSH_CHECK(dst != NULL, TS_EBADMSG);
    memcpy(dst, elf + ph[i].p_offset, r.end - r.start);
  }

  const uint32_t* header =
      armguest_g2h(g, header_addr, 6 * sizeof(uint32_t), false);
  TSH_CHECK(header != NULL, TS_EBADMSG);
  *info = (armguest_coreapp_t){
      .startup = header[0],
      .stack_start = header[1],
      .stack_size = header[2],
      .tls_start = header[3],
      .tls_size = header[4],
      .app_entry = header[5],
  };

  if (full) {
    // The flashed image: all segments loaded from flash, at their load
    // addresses (as in firmware.bin)
    uint32_t start = UINT32_MAX, end = 0;
    for (size_t i = 0; i < eh->e_phnum; i++) {
      if (ph[i].p_type == PT_LOAD && ph[i].p_filesz > 0 &&
          ph[i].p_paddr < GUEST_SRAM) {
        start = MIN(start, ph[i].p_paddr);
        end = MAX(end, ph[i].p_paddr + ph[i].p_filesz);
      }
    }
    TSH_CHECK(start < end, TS_EBADMSG);
    info->image = calloc(1, end - start);
    TSH_CHECK(info->image != NULL, TS_ENOMEM);
    info->image_addr = start;
    info->image_size = end - start;
    for (size_t i = 0; i < eh->e_phnum; i++) {
      if (ph[i].p_type == PT_LOAD && ph[i].p_filesz > 0 &&
          ph[i].p_paddr < GUEST_SRAM) {
        memcpy(info->image + (ph[i].p_paddr - start), elf + ph[i].p_offset,
               ph[i].p_filesz);
      }
    }
  }

cleanup:
  free(elf);
  TSH_RETURN;
}

// --------------------------------------------------------------------------
// Running the guest
// --------------------------------------------------------------------------

// Watchdog thread: stops the guest when its deadline passes in guest code
static void* watchdog_thread(void* arg) {
  armguest_t* g = arg;
  pthread_mutex_lock(&g->wd_lock);
  while (!g->wd_quit) {
    if (g->wd_paused == 0 && ticks_expired(g->wd_deadline)) {
      g->wd_expired = true;
      // Repeated, as a stop between two emulation runs is lost
      uc_emu_stop(g->uc);
    }
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_nsec += WATCHDOG_PERIOD_MS * 1000000L;
    if (t.tv_nsec >= 1000000000L) {
      t.tv_sec++;
      t.tv_nsec -= 1000000000L;
    }
    pthread_cond_timedwait(&g->wd_cv, &g->wd_lock, &t);
  }
  pthread_mutex_unlock(&g->wd_lock);
  return NULL;
}

bool armguest_enable_watchdog(armguest_t* g, uint32_t timeout_ms) {
  if (g->wd_enabled || timeout_ms == 0) {
    return false;
  }
  g->wd_timeout = timeout_ms;
  if (pthread_create(&g->wd_thread, NULL, watchdog_thread, g) != 0) {
    return false;
  }
  g->wd_enabled = true;
  return true;
}

void armguest_watchdog_kick(armguest_t* g) {
  if (g->wd_enabled) {
    pthread_mutex_lock(&g->wd_lock);
    g->wd_deadline = ticks_timeout(g->wd_timeout);
    pthread_mutex_unlock(&g->wd_lock);
  }
}

// Host code runs for the guest, or the guest stops running
static void watchdog_pause(armguest_t* g) {
  if (g->wd_enabled) {
    pthread_mutex_lock(&g->wd_lock);
    g->wd_paused++;
    pthread_mutex_unlock(&g->wd_lock);
  }
}

// Guest code runs again; `start` arms the watchdog, as scheduling the task
// does on hardware
static void watchdog_resume(armguest_t* g, bool start) {
  if (g->wd_enabled) {
    pthread_mutex_lock(&g->wd_lock);
    if (start) {
      g->wd_deadline = ticks_timeout(g->wd_timeout);
    }
    g->wd_paused--;
    // Expired during a syscall: stopped as soon as it returns
    if (g->wd_paused == 0 && ticks_expired(g->wd_deadline)) {
      g->wd_expired = true;
      uc_emu_stop(g->uc);
    }
    pthread_mutex_unlock(&g->wd_lock);
  }
}

static bool watchdog_expired(armguest_t* g) {
  bool expired = false;
  if (g->wd_enabled) {
    pthread_mutex_lock(&g->wd_lock);
    expired = g->wd_expired;
    pthread_mutex_unlock(&g->wd_lock);
  }
  return expired;
}

static void handle_intr(uc_engine* uc, uint32_t intno, armguest_t* g) {
  char msg[64];

  if (intno != UC_INTR_SWI) {
    snprintf(msg, sizeof(msg), "CPU exception %u at 0x%08x", intno,
             reg(uc, UC_ARM_REG_PC));
    fault(g, msg);
    return;
  }

  // The PC is past the 16-bit `svc #imm` instruction
  uint32_t pc = reg(uc, UC_ARM_REG_PC);
  uint8_t imm = 0;
  if (uc_mem_read(uc, pc - 2, &imm, 1) != UC_ERR_OK || imm != SVC_SYSCALL) {
    snprintf(msg, sizeof(msg), "unsupported svc #%u at 0x%08x", imm, pc - 2);
    fault(g, msg);
    return;
  }

  uint32_t number = reg(uc, UC_ARM_REG_R6);
  uint32_t args[6];
  static const int arg_regs[6] = {UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                  UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5};
  for (int i = 0; i < 6; i++) {
    args[i] = reg(uc, arg_regs[i]);
  }

  if (number == SYSCALL_RETURN_FROM_CALLBACK) {
    if (g->depth < 2) {
      fault(g, "return from callback outside of a callback");
      return;
    }
    g->callback_done = true;
    g->callback_result = args[0];
    uc_emu_stop(uc);
    return;
  }

  if (!arm_syscall_handler(g, number, args)) {
    snprintf(msg, sizeof(msg), "syscall %u denied", number);
    fault(g, msg);
    return;
  }
  // As on hardware, both result registers are written back
  uc_reg_write(uc, UC_ARM_REG_R0, &args[0]);
  uc_reg_write(uc, UC_ARM_REG_R1, &args[1]);
}

static void hook_intr(uc_engine* uc, uint32_t intno, void* user_data) {
  armguest_t* g = user_data;
  // As on hardware, a syscall (and a callback from it) is not interrupted
  watchdog_pause(g);
  handle_intr(uc, intno, g);
  watchdog_resume(g, false);
}

static bool hook_invalid(uc_engine* uc, uc_mem_type type, uint64_t address,
                         int size, int64_t value, void* user_data) {
  armguest_t* g = user_data;
  char msg[96];
  snprintf(msg, sizeof(msg), "invalid memory access (%d) at 0x%08x, pc 0x%08x",
           (int)type, (uint32_t)address, reg(uc, UC_ARM_REG_PC));
  fault(g, msg);
  return false;
}

armguest_t* armguest_create(applet_t* applet) {
  armguest_t* g = calloc(1, sizeof(armguest_t));
  if (g == NULL) {
    return NULL;
  }
  g->applet = applet;
  g->window_next = GUEST_WINDOW;
  pthread_mutex_init(&g->wd_lock, NULL);
  pthread_cond_init(&g->wd_cv, NULL);
  // Not running yet
  g->wd_paused = 1;

  uc_hook hook;
  if (uc_open(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS, &g->uc) !=
          UC_ERR_OK ||
      uc_ctl_set_cpu_model(g->uc, UC_CPU_ARM_CORTEX_M33) != UC_ERR_OK ||
      // Return address of guest calls; never executed
      uc_mem_map(g->uc, GUEST_EXIT, PAGE_SIZE, UC_PROT_EXEC) != UC_ERR_OK ||
      uc_hook_add(g->uc, &hook, UC_HOOK_INTR, hook_intr, g, 1, 0) !=
          UC_ERR_OK ||
      uc_hook_add(g->uc, &hook, UC_HOOK_MEM_INVALID, hook_invalid, g, 1, 0) !=
          UC_ERR_OK) {
    armguest_destroy(g);
    return NULL;
  }
  return g;
}

void armguest_destroy(armguest_t* g) {
  if (g == NULL) {
    return;
  }
  if (g->wd_enabled) {
    pthread_mutex_lock(&g->wd_lock);
    g->wd_quit = true;
    pthread_cond_signal(&g->wd_cv);
    pthread_mutex_unlock(&g->wd_lock);
    pthread_join(g->wd_thread, NULL);
  }
  pthread_cond_destroy(&g->wd_cv);
  pthread_mutex_destroy(&g->wd_lock);
  if (g->uc != NULL) {
    uc_close(g->uc);
  }
  for (size_t i = 0; i < g->region_count; i++) {
    if (g->regions[i].owned) {
      free(g->regions[i].host);
    }
  }
  free(g);
}

applet_t* armguest_applet(armguest_t* g) { return g->applet; }

uint32_t armguest_sp(armguest_t* g) { return reg(g->uc, UC_ARM_REG_SP); }

bool armguest_in_callback(armguest_t* g) { return g->depth > 1; }

uint32_t armguest_call(armguest_t* g, uint32_t entry, uint32_t sp, uint32_t r0,
                       uint32_t r1, uint32_t r2) {
  uc_engine* uc = g->uc;

  // A call from a syscall handler must not disturb the interrupted guest
  uc_context* saved = NULL;
  if (g->depth > 0) {
    if (uc_context_alloc(uc, &saved) != UC_ERR_OK ||
        uc_context_save(uc, saved) != UC_ERR_OK) {
      error_shutdown("armguest: cannot save context");
    }
  }

  uint32_t lr = GUEST_EXIT | 1;
  // Aligned to 8 bytes, as `systask_push_call()` does on hardware
  sp &= ~7u;
  uc_reg_write(uc, UC_ARM_REG_SP, &sp);
  uc_reg_write(uc, UC_ARM_REG_LR, &lr);
  uc_reg_write(uc, UC_ARM_REG_R0, &r0);
  uc_reg_write(uc, UC_ARM_REG_R1, &r1);
  uc_reg_write(uc, UC_ARM_REG_R2, &r2);

  // Only the outermost call arms the watchdog: a callback runs in a syscall
  bool outermost = g->depth == 0;
  if (outermost) {
    watchdog_resume(g, true);
  }

  g->depth++;
  g->callback_done = false;
  uint32_t pc = entry;
  uc_err err;
  for (;;) {
    err = uc_emu_start(uc, pc | 1, GUEST_EXIT, 0, 0);
    pc = reg(uc, UC_ARM_REG_PC);
    if (watchdog_expired(g)) {
      fault(g, "watchdog timeout");
    }
    // Stopping a nested call also stops the call it interrupted: resume it
    if (err != UC_ERR_OK || pc == GUEST_EXIT || g->callback_done ||
        g->fault[0] != '\0') {
      break;
    }
  }
  g->depth--;

  if (outermost) {
    watchdog_pause(g);
  }

  uint32_t result = reg(uc, UC_ARM_REG_R0);
  if (g->callback_done) {
    g->callback_done = false;
    result = g->callback_result;
  } else if (g->fault[0] == '\0' && (err != UC_ERR_OK || pc != GUEST_EXIT)) {
    snprintf(g->fault, sizeof(g->fault), "emulation stopped at 0x%08x: %s", pc,
             uc_strerror(err));
  }

  if (saved != NULL) {
    uc_context_restore(uc, saved);
    uc_context_free(saved);
  }

  if (g->fault[0] != '\0') {
    // Terminates the task, as a fault does on hardware
    LOG_ERR("guest fault: %s", g->fault);
    systask_exit_fatal(NULL, g->fault, strlen(g->fault), "armguest",
                       strlen("armguest"), 0);
  }

  return result;
}
