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

#include <sec/slh_secure_bench.h>

/// package: trezorcrypto.slh_benchmark

/// def work_bytes(variant: int, params: int, flags: int = 0) -> int:
///     """Size of the work buffer run() needs for this hash backend and
///     parameter set, or 0 if the backend is not built on this device (the
///     HASH peripheral backends exist only on STM32U5); flags as run()'s
///     (e.g. a kernel instance)."""
static mp_obj_t mod_slh_benchmark_work_bytes(size_t n_args,
                                             const mp_obj_t *args) {
  uint32_t variant = trezor_obj_get_uint(args[0]);
  uint32_t params = trezor_obj_get_uint(args[1]);
  uint32_t flags = n_args > 2 ? trezor_obj_get_uint(args[2]) : 0;
  return mp_obj_new_int_from_uint(slh_secure_bench(
      SLH_SECURE_OP_WORK_BYTES | flags, variant, params, NULL, 0));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mod_slh_benchmark_work_bytes_obj, 2,
                                           3, mod_slh_benchmark_work_bytes);

/// def features(variant: int, params: int, flags: int = 0) -> int:
///     """What the world (or kernel copy, in flags) running this backend
///     and parameter set is built with: 1 verify, 2 redundant
///     computation, 4 per-root checks, 8 steps, 16 probes."""
static mp_obj_t mod_slh_benchmark_features(size_t n_args,
                                           const mp_obj_t *args) {
  uint32_t variant = trezor_obj_get_uint(args[0]);
  uint32_t params = trezor_obj_get_uint(args[1]);
  uint32_t flags = n_args > 2 ? trezor_obj_get_uint(args[2]) : 0;
  return mp_obj_new_int_from_uint(slh_secure_bench(
      SLH_SECURE_OP_FEATURES | flags, variant, params, NULL, 0));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mod_slh_benchmark_features_obj, 2, 3,
                                           mod_slh_benchmark_features);

/// def where(variant: int, params: int, flags: int) -> int:
///     """Which world runs this backend and parameter set with these flags
///     (0x400: secmon if it has them): 1 kernel, 2 secmon, 3 emulator,
///     0 none."""
static mp_obj_t mod_slh_benchmark_where(mp_obj_t variant_obj,
                                        mp_obj_t params_obj,
                                        mp_obj_t flags_obj) {
  uint32_t variant = trezor_obj_get_uint(variant_obj);
  uint32_t params = trezor_obj_get_uint(params_obj);
  uint32_t flags = trezor_obj_get_uint(flags_obj);
  return mp_obj_new_int_from_uint(
      slh_secure_bench(SLH_SECURE_OP_WHERE | flags, variant, params, NULL, 0));
}
static MP_DEFINE_CONST_FUN_OBJ_3(mod_slh_benchmark_where_obj,
                                 mod_slh_benchmark_where);

/// def run(op: int, variant: int, params: int, work: bytearray | None) -> bool:
///     """One SLH-DSA operation in the secure world, on the key, top-tree
///     cache and signature kept in work: 1 hash known answers, 2 keygen,
///     3 sign with the top tree cached, 4 sign rebuilding every tree,
///     5 verify, 6 key and signature against known answers, 8 official
///     vectors (NIST ACVP, SHRINCS BIP)."""
static mp_obj_t mod_slh_benchmark_run(size_t n_args, const mp_obj_t *args) {
  uint32_t op = trezor_obj_get_uint(args[0]);
  uint32_t variant = trezor_obj_get_uint(args[1]);
  uint32_t params = trezor_obj_get_uint(args[2]);
  uint32_t base = op & 0xFF;
  if (base == SLH_SECURE_OP_WORK_BYTES || base == SLH_SECURE_OP_WHERE) {
    mp_raise_ValueError(MP_ERROR_TEXT("Use work_bytes() or where()"));
  }
  mp_buffer_info_t work = {0};
  if (args[3] != mp_const_none) {
    mp_get_buffer_raise(args[3], &work, MP_BUFFER_RW);
  }
  return mp_obj_new_bool(
      slh_secure_bench(op, variant, params, work.buf, work.len) != 0);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mod_slh_benchmark_run_obj, 4, 4,
                                           mod_slh_benchmark_run);

/// def run_value(op: int, variant: int, params: int, work: bytearray) -> int:
///     """An operation whose result is a number: 12 begin a stepped
///     signature (returns the total progress), 13 its next step (the
///     progress done), 14 finish it (1 if complete); 17 to 19 the same for
///     a stepped key generation; 21 Tropic pings (the number done); 22 a
///     profiled signature, 23 a field of its profile; 24 a memory test
///     (a checksum, or the work buffer's address); 0 on failure."""
static mp_obj_t mod_slh_benchmark_run_value(size_t n_args,
                                            const mp_obj_t *args) {
  uint32_t op = trezor_obj_get_uint(args[0]);
  uint32_t variant = trezor_obj_get_uint(args[1]);
  uint32_t params = trezor_obj_get_uint(args[2]);
  uint32_t base = op & 0xFF;
  if ((base < SLH_SECURE_OP_SIGN_BEGIN || base > SLH_SECURE_OP_KEYGEN_FINISH) &&
      (base < SLH_SECURE_OP_TROPIC_PING || base > SLH_SECURE_OP_MEM_BENCH)) {
    mp_raise_ValueError(MP_ERROR_TEXT("Not a stepped-signing operation"));
  }
  mp_buffer_info_t work = {0};
  mp_get_buffer_raise(args[3], &work, MP_BUFFER_RW);
  return mp_obj_new_int_from_uint(
      slh_secure_bench(op, variant, params, work.buf, work.len));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mod_slh_benchmark_run_value_obj, 4,
                                           4, mod_slh_benchmark_run_value);

// A short string kept outside the MicroPython heap, so it survives the end
// of a session (and the main-loop restart of debug builds).
static char slh_benchmark_stash_buf[96];
static size_t slh_benchmark_stash_len;
static bool slh_benchmark_stash_set;

/// def stash(value: str | None) -> str | None:
///     """Keep value (at most 95 bytes) for a later session; return the value
///     kept before. A benchmark run with the USB stack stopped leaves its
///     result here for the host to read after reconnecting."""
static mp_obj_t mod_slh_benchmark_stash(mp_obj_t value_obj) {
  mp_obj_t prev = mp_const_none;
  if (slh_benchmark_stash_set) {
    prev = mp_obj_new_str(slh_benchmark_stash_buf, slh_benchmark_stash_len);
  }
  slh_benchmark_stash_set = false;
  if (value_obj != mp_const_none) {
    size_t len = 0;
    const char *value = mp_obj_str_get_data(value_obj, &len);
    if (len >= sizeof(slh_benchmark_stash_buf)) {
      len = sizeof(slh_benchmark_stash_buf) - 1;
    }
    memcpy(slh_benchmark_stash_buf, value, len);
    slh_benchmark_stash_len = len;
    slh_benchmark_stash_set = true;
  }
  return prev;
}
static MP_DEFINE_CONST_FUN_OBJ_1(mod_slh_benchmark_stash_obj,
                                 mod_slh_benchmark_stash);

static const mp_rom_map_elem_t mod_slh_benchmark_globals_table[] = {
    {MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_slh_benchmark)},
    {MP_ROM_QSTR(MP_QSTR_work_bytes),
     MP_ROM_PTR(&mod_slh_benchmark_work_bytes_obj)},
    {MP_ROM_QSTR(MP_QSTR_where), MP_ROM_PTR(&mod_slh_benchmark_where_obj)},
    {MP_ROM_QSTR(MP_QSTR_features),
     MP_ROM_PTR(&mod_slh_benchmark_features_obj)},
    {MP_ROM_QSTR(MP_QSTR_run), MP_ROM_PTR(&mod_slh_benchmark_run_obj)},
    {MP_ROM_QSTR(MP_QSTR_run_value),
     MP_ROM_PTR(&mod_slh_benchmark_run_value_obj)},
    {MP_ROM_QSTR(MP_QSTR_stash), MP_ROM_PTR(&mod_slh_benchmark_stash_obj)},
};
static MP_DEFINE_CONST_DICT(mod_slh_benchmark_globals,
                            mod_slh_benchmark_globals_table);
static const mp_obj_module_t mod_slh_benchmark = {
    .base = {&mp_type_module},
    .globals = (mp_obj_dict_t *)&mod_slh_benchmark_globals};
