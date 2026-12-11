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

// RF test steps for the STM32's autonomous RF test run (prodtest
// rf-test-run).
//
// Each step is one shell command that runs for a fixed time and then prints
// exactly one result line starting with "RFT ", which the STM32 parses:
//
//   rft_info                              -> RFT INFO <version> <device-id>
//   rft_carrier <ch> <dBm> <ms>           -> RFT OK
//   rft_emit <block> <mask> <ch> <dBm> <ms> -> RFT OK tx=<n>
//   rft_rxp <peer-id> <ch> <ms>           -> RFT OK good=.. crc=.. ...
//   rft_rxe <ch> <ms>                     -> RFT OK rssi_n=.. ...
//   (any failure)                         -> RFT ERR <errno>
//
// The steps drive the RADIO registers directly with a proprietary frame on
// the BLE 1M PHY, compatible with the RF laboratory firmware of the reference
// equipment (frame "RFL1": block ID, 64-bit device ID, sequence number, 0xF0
// fill, 24-bit CRC). Nothing is transmitted unless a step asks for it.

#include <errno.h>
#include <stdlib.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/shell/shell.h>

#include <hal/nrf_radio.h>

#include <radio_test.h>

#if defined(CONFIG_SOC_SERIES_NRF52X)

#define RFT_VERSION 1

// Frame payload length, without the length byte
#define FRAME_LEN 32U
// Mask slot length of the emit step
#define SLOT_MS 20U
// Gap between two emitted frames, so that a receiver re-arming after each
// frame (normal ramp-up) catches every one of them
#define FRAME_GAP_US 300U
// Limits matching the STM32 side
#define MAX_CHANNEL 80U
#define MAX_STEP_MS 60000U
// Bound of a single radio state change
#define EVENT_TIMEOUT_US 2000U

// Frame layout (offsets in `frame`, after the length byte at 0)
#define OFS_MAGIC 1
#define OFS_BLOCK 5
#define OFS_ID_LO 9
#define OFS_ID_HI 13
#define OFS_SEQ 17
#define OFS_FILL 21

static uint8_t frame[FRAME_LEN + 1] __aligned(4);

static uint32_t elapsed_us(uint32_t start) {
  return k_cyc_to_us_floor32(k_cycle_get_32() - start);
}

static bool wait_event(volatile uint32_t *event) {
  uint32_t start = k_cycle_get_32();
  while (!*event) {
    if (elapsed_us(start) > EVENT_TIMEOUT_US) {
      return false;
    }
    k_busy_wait(1);
  }
  return true;
}

static bool stop_radio(void) {
  NRF_RADIO->SHORTS = 0;
  NRF_RADIO->INTENCLR = 0xFFFFFFFF;
  if (NRF_RADIO->STATE == RADIO_STATE_STATE_Disabled) {
    return true;
  }
  NRF_RADIO->EVENTS_DISABLED = 0;
  NRF_RADIO->TASKS_DISABLE = 1;
  return wait_event(&NRF_RADIO->EVENTS_DISABLED);
}

static bool setup(uint32_t channel, int power) {
  // Make sure the radio test shell commands left nothing running, including
  // a pending rx_measure that would cancel the radio later
  radio_lab_prepare();
  if (!stop_radio()) {
    return false;
  }
  NRF_RADIO->MODE = RADIO_MODE_MODE_Ble_1Mbit;
  NRF_RADIO->MODECNF0 = 0;
  NRF_RADIO->FREQUENCY = channel;
  NRF_RADIO->TXPOWER = (uint8_t)power;
  // One length byte, no S0/S1
  NRF_RADIO->PCNF0 = 8;
  NRF_RADIO->PCNF1 = FRAME_LEN | (3UL << RADIO_PCNF1_BALEN_Pos);
  NRF_RADIO->BASE0 = 0x58FE8100;
  NRF_RADIO->PREFIX0 = 0x6A;
  NRF_RADIO->TXADDRESS = 0;
  NRF_RADIO->RXADDRESSES = 1;
  NRF_RADIO->CRCCNF = 3 | (1UL << RADIO_CRCCNF_SKIPADDR_Pos);
  NRF_RADIO->CRCPOLY = 0x00065B;
  NRF_RADIO->CRCINIT = 0x555555;
  NRF_RADIO->PACKETPTR = (uint32_t)frame;
  NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->EVENTS_CRCOK = 0;
  NRF_RADIO->EVENTS_CRCERROR = 0;
  return true;
}

static void put32(uint8_t *p, uint32_t x) { memcpy(p, &x, 4); }

static uint32_t get32(const uint8_t *p) {
  uint32_t x;
  memcpy(&x, p, 4);
  return x;
}

// Parses an unsigned number (base 10 or 16) of at most `max_digits` digits
static bool parse_u32(const char *s, int base, size_t max_digits,
                      uint32_t *value) {
  size_t len = strlen(s);
  if (len == 0 || len > max_digits) {
    return false;
  }
  for (size_t i = 0; i < len; i++) {
    char c = s[i];
    bool ok =
        (c >= '0' && c <= '9') ||
        (base == 16 && ((c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')));
    if (!ok) {
      return false;
    }
  }
  *value = strtoul(s, NULL, base);
  return true;
}

static bool parse_channel(const char *s, uint32_t *channel) {
  return parse_u32(s, 10, 2, channel) && *channel <= MAX_CHANNEL;
}

static bool parse_duration(const char *s, uint32_t *ms) {
  return parse_u32(s, 10, 5, ms) && *ms > 0 && *ms <= MAX_STEP_MS;
}

static bool parse_power(const char *s, int *power) {
  static const char *const levels[] = {"4", "0", "-4", "-8", "-12"};
  for (size_t i = 0; i < ARRAY_SIZE(levels); i++) {
    if (strcmp(s, levels[i]) == 0) {
      *power = atoi(s);
      return true;
    }
  }
  return false;
}

// Prints the failure line and returns the error for the shell
static int fail(const struct shell *sh, int err) {
  stop_radio();
  shell_print(sh, "RFT ERR %d", err);
  return err;
}

static int cmd_info(const struct shell *sh, size_t argc, char **argv) {
  ARG_UNUSED(argc);
  ARG_UNUSED(argv);
  shell_print(sh, "RFT INFO %d %08x%08x", RFT_VERSION, NRF_FICR->DEVICEID[1],
              NRF_FICR->DEVICEID[0]);
  return 0;
}

static int cmd_carrier(const struct shell *sh, size_t argc, char **argv) {
  uint32_t channel, ms;
  int power;
  if (argc != 4 || !parse_channel(argv[1], &channel) ||
      !parse_power(argv[2], &power) || !parse_duration(argv[3], &ms)) {
    return fail(sh, -EINVAL);
  }
  if (!setup(channel, power)) {
    return fail(sh, -EIO);
  }

  // A ramped-up transmitter without a started packet sends an unmodulated
  // carrier
  NRF_RADIO->EVENTS_READY = 0;
  NRF_RADIO->TASKS_TXEN = 1;
  if (!wait_event(&NRF_RADIO->EVENTS_READY)) {
    return fail(sh, -EIO);
  }
  k_busy_wait(ms * 1000);

  if (!stop_radio()) {
    return fail(sh, -EIO);
  }
  shell_print(sh, "RFT OK");
  return 0;
}

static int cmd_emit(const struct shell *sh, size_t argc, char **argv) {
  uint32_t block, mask, channel, ms;
  int power;
  if (argc != 6 || !parse_u32(argv[1], 16, 8, &block) ||
      !parse_u32(argv[2], 16, 8, &mask) || !parse_channel(argv[3], &channel) ||
      !parse_power(argv[4], &power) || !parse_duration(argv[5], &ms)) {
    return fail(sh, -EINVAL);
  }
  if (!setup(channel, power)) {
    return fail(sh, -EIO);
  }

  frame[0] = FRAME_LEN;
  memcpy(frame + OFS_MAGIC, "RFL1", 4);
  put32(frame + OFS_BLOCK, block);
  put32(frame + OFS_ID_LO, NRF_FICR->DEVICEID[0]);
  put32(frame + OFS_ID_HI, NRF_FICR->DEVICEID[1]);
  memset(frame + OFS_FILL, 0xF0, FRAME_LEN + 1 - OFS_FILL);

  uint32_t start = k_cycle_get_32();
  uint32_t sent = 0;
  // Start time of the gap after the last frame, valid while `active`
  uint32_t frame_end = 0;
  bool active = false;
  bool in_flight = false;
  bool ok = true;

  while (ok && elapsed_us(start) < ms * 1000) {
    uint32_t slot = elapsed_us(start) / (SLOT_MS * 1000);
    bool on = (mask >> (slot % 32)) & 1;

    if (in_flight && NRF_RADIO->EVENTS_END) {
      NRF_RADIO->EVENTS_END = 0;
      in_flight = false;
      sent++;
      frame_end = k_cycle_get_32();
    }

    if (!in_flight) {
      if (on && !active) {
        // Ramp up; the first frame starts right away
        put32(frame + OFS_SEQ, sent);
        NRF_RADIO->SHORTS = RADIO_SHORTS_READY_START_Msk;
        NRF_RADIO->EVENTS_READY = 0;
        NRF_RADIO->EVENTS_END = 0;
        NRF_RADIO->TASKS_TXEN = 1;
        ok = wait_event(&NRF_RADIO->EVENTS_READY);
        active = true;
        in_flight = true;
      } else if (on && elapsed_us(frame_end) >= FRAME_GAP_US) {
        put32(frame + OFS_SEQ, sent);
        NRF_RADIO->TASKS_START = 1;
        in_flight = true;
      } else if (!on && active) {
        ok = stop_radio();
        active = false;
      }
    }
    k_busy_wait(5);
  }

  // Complete the frame in flight, so that the count is exact
  if (ok && in_flight) {
    ok = wait_event(&NRF_RADIO->EVENTS_END);
    if (ok) {
      sent++;
    }
  }
  if (!stop_radio() || !ok) {
    return fail(sh, -EIO);
  }
  shell_print(sh, "RFT OK tx=%u", sent);
  return 0;
}

static bool rx_enable(void) {
  NRF_RADIO->SHORTS = RADIO_SHORTS_READY_START_Msk |
                      RADIO_SHORTS_END_DISABLE_Msk |
                      RADIO_SHORTS_ADDRESS_RSSISTART_Msk;
  NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->EVENTS_DISABLED = 0;
  NRF_RADIO->EVENTS_READY = 0;
  NRF_RADIO->EVENTS_RSSIEND = 0;
  NRF_RADIO->TASKS_RXEN = 1;
  return wait_event(&NRF_RADIO->EVENTS_READY);
}

typedef struct {
  uint32_t n;
  int32_t sum;
  int min;
  int max;
} rssi_stats_t;

static void rssi_add(rssi_stats_t *s, int rssi) {
  if (s->n == 0 || rssi < s->min) {
    s->min = rssi;
  }
  if (s->n == 0 || rssi > s->max) {
    s->max = rssi;
  }
  s->sum += rssi;
  s->n++;
}

static int rssi_avg(const rssi_stats_t *s) {
  return s->n > 0 ? (int)(s->sum / (int32_t)s->n) : 0;
}

static int cmd_rx_packets(const struct shell *sh, size_t argc, char **argv) {
  uint32_t channel, ms;
  uint32_t peer_hi, peer_lo;
  if (argc != 4 || strlen(argv[1]) != 16 || !parse_channel(argv[2], &channel) ||
      !parse_duration(argv[3], &ms)) {
    return fail(sh, -EINVAL);
  }
  char half[9] = {0};
  memcpy(half, argv[1], 8);
  if (!parse_u32(half, 16, 8, &peer_hi) ||
      !parse_u32(argv[1] + 8, 16, 8, &peer_lo)) {
    return fail(sh, -EINVAL);
  }

  if (!setup(channel, 0) || !rx_enable()) {
    return fail(sh, -EIO);
  }

  uint32_t good = 0, crc_bad = 0, foreign = 0, duplicates = 0;
  uint32_t first_seq = 0, last_seq = 0;
  rssi_stats_t rssi = {0};
  bool ok = true;

  uint32_t start = k_cycle_get_32();
  while (elapsed_us(start) < ms * 1000) {
    if (NRF_RADIO->EVENTS_END) {
      if (!wait_event(&NRF_RADIO->EVENTS_DISABLED)) {
        ok = false;
        break;
      }
      if (!NRF_RADIO->CRCSTATUS) {
        crc_bad++;
      } else if (frame[0] != FRAME_LEN ||
                 memcmp(frame + OFS_MAGIC, "RFL1", 4) != 0 ||
                 get32(frame + OFS_ID_LO) != peer_lo ||
                 get32(frame + OFS_ID_HI) != peer_hi) {
        foreign++;
      } else {
        bool fill_ok = true;
        for (unsigned i = OFS_FILL; i <= FRAME_LEN; i++) {
          if (frame[i] != 0xF0) {
            fill_ok = false;
          }
        }
        uint32_t seq = get32(frame + OFS_SEQ);
        if (!fill_ok) {
          foreign++;
        } else if (good > 0 && seq <= last_seq) {
          duplicates++;
        } else {
          if (good == 0) {
            first_seq = seq;
          }
          last_seq = seq;
          good++;
          if (NRF_RADIO->EVENTS_RSSIEND) {
            rssi_add(&rssi, -(int)NRF_RADIO->RSSISAMPLE);
          }
        }
      }
      if (!rx_enable()) {
        ok = false;
        break;
      }
    }
    k_busy_wait(5);
  }

  if (!stop_radio() || !ok) {
    return fail(sh, -EIO);
  }
  shell_print(sh,
              "RFT OK good=%u crc=%u foreign=%u dup=%u first=%u last=%u "
              "rssi_n=%u rssi_min=%d rssi_avg=%d rssi_max=%d",
              good, crc_bad, foreign, duplicates, first_seq, last_seq, rssi.n,
              rssi.min, rssi_avg(&rssi), rssi.max);
  return 0;
}

static int cmd_rx_energy(const struct shell *sh, size_t argc, char **argv) {
  uint32_t channel, ms;
  if (argc != 3 || !parse_channel(argv[1], &channel) ||
      !parse_duration(argv[2], &ms)) {
    return fail(sh, -EINVAL);
  }
  if (!setup(channel, 0)) {
    return fail(sh, -EIO);
  }

  // Stay in RX without decoding anything; sample the RSSI once a millisecond
  NRF_RADIO->SHORTS = RADIO_SHORTS_READY_START_Msk | RADIO_SHORTS_END_START_Msk;
  NRF_RADIO->EVENTS_READY = 0;
  NRF_RADIO->TASKS_RXEN = 1;
  if (!wait_event(&NRF_RADIO->EVENTS_READY)) {
    return fail(sh, -EIO);
  }

  rssi_stats_t rssi = {0};
  uint32_t timeouts = 0;
  uint32_t start = k_cycle_get_32();
  uint32_t next_sample = 0;

  while (elapsed_us(start) < ms * 1000) {
    uint32_t t = elapsed_us(start);
    if (t >= next_sample) {
      NRF_RADIO->TASKS_RSSISTOP = 1;
      NRF_RADIO->EVENTS_RSSIEND = 0;
      NRF_RADIO->TASKS_RSSISTART = 1;
      if (wait_event(&NRF_RADIO->EVENTS_RSSIEND)) {
        rssi_add(&rssi, -(int)NRF_RADIO->RSSISAMPLE);
      } else {
        timeouts++;
      }
      next_sample += 1000;
    }
    k_busy_wait(10);
  }

  if (!stop_radio() || timeouts > 0) {
    return fail(sh, -EIO);
  }
  shell_print(sh, "RFT OK rssi_n=%u rssi_min=%d rssi_avg=%d rssi_max=%d",
              rssi.n, rssi.min, rssi_avg(&rssi), rssi.max);
  return 0;
}

SHELL_CMD_REGISTER(rft_info, NULL, "RF test step protocol version and ID",
                   cmd_info);
SHELL_CMD_REGISTER(rft_carrier, NULL, "<ch> <dBm> <ms>: unmodulated carrier",
                   cmd_carrier);
SHELL_CMD_REGISTER(rft_emit, NULL,
                   "<block> <mask> <ch> <dBm> <ms>: test frames, 20 ms slots",
                   cmd_emit);
SHELL_CMD_REGISTER(rft_rxp, NULL, "<peer-id> <ch> <ms>: count test frames",
                   cmd_rx_packets);
SHELL_CMD_REGISTER(rft_rxe, NULL, "<ch> <ms>: channel energy (RSSI)",
                   cmd_rx_energy);

#endif  // CONFIG_SOC_SERIES_NRF52X
