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

#ifdef USE_BLE

#include <trezor_bsp.h>
#include <trezor_model.h>
#include <trezor_rtl.h>

#include <io/ble.h>
#include <io/nrf.h>
#include <io/usb.h>
#include <rtl/cli.h>
#include <sys/sysevent.h>
#include <sys/systick.h>
#include <sys/systimer.h>

#ifdef USE_BLE_CONSOLE
#include <io/ble_console.h>
#include <rtl/printf.h>
#include <sys/cpuid.h>

#include "sha2.h"
#endif

#include "console.h"
#include "prodtest_ble.h"
#include "prodtest_error_codes.h"

// When set, the BLE monitoring loop (ble-monitor) is the sole consumer of BLE
// events and handles pairing confirmation manually, so the periodic timer must
// not drain the event queue nor auto-accept pairing requests.
static volatile bool g_ble_monitor_active = false;

void ble_timer_cb(void* context) {
  if (g_ble_monitor_active) {
    return;
  }

  ble_event_t e = {0};

  bool event_received = ble_get_event(&e);

  if (event_received) {
    switch (e.type) {
      case BLE_PAIRING_REQUEST:
        ble_allow_pairing(e.data);
      default:
        break;
    }
  }
}

// Starts the periodic timer that drains BLE events and auto-accepts pairing.
// Idempotent.
static bool ble_timer_start(void) {
  static systimer_t* timer = NULL;

  if (timer == NULL) {
    timer = systimer_create(ble_timer_cb, NULL);
    if (timer == NULL) {
      return false;
    }
    systimer_set_periodic(timer, 10);
  }

  return true;
}

static bool ensure_ble_init(cli_t* cli) {
  cli_trace(cli, "Initializing the BLE...");
  if (!ble_init()) {
    cli_error(cli, PRODTEST_ERR_BLE_INIT, "Cannot initialize BLE.");
    return false;
  }

  if (!ble_timer_start()) {
    cli_error(cli, PRODTEST_ERR_BLE_TIMER_CREATE, "Cannot create timer.");
    return false;
  }

  return true;
}

#ifdef USE_BLE_CONSOLE
// Advertising name of the console; set once at boot, reused on every
// re-entry into pairing mode.
static char g_console_adv_name[BLE_ADV_NAME_LEN + 1] = {0};
static uint16_t g_console_adv_name_len = 0;

// Do not re-enter pairing mode more often than this. Entering it flushes the
// BLE event queue, so a pairing request in flight must not be flushed away.
#define CONSOLE_READVERTISE_PERIOD_MS 1000

void prodtest_ble_console_tick(void) {
  static uint32_t deadline = 0;

  if (g_console_adv_name_len == 0 || !ticks_expired(deadline)) {
    return;
  }

  // Once the operator talks over USB the radio is theirs: the BLE test
  // commands must not have their advertising undone from here.
  if (console_active() == CONSOLE_BACKEND_USB) {
    return;
  }

  ble_state_t state = {0};
  ble_get_state(&state);

  if (!state.state_known || state.connected || state.pairing ||
      state.pairing_requested) {
    return;
  }

  // Idle and not accepting pairing: after a disconnect the driver falls back
  // to whitelist advertising for bonded peers, but the host forgets its bond
  // every session and needs a fresh pairing. Go back to pairing mode.
  ble_enter_pairing_mode((const uint8_t*)g_console_adv_name,
                         g_console_adv_name_len);
  deadline = ticks_timeout(CONSOLE_READVERTISE_PERIOD_MS);
}

bool prodtest_ble_console_start(void) {
  if (!ble_init() || !ble_timer_start()) {
    return false;
  }

  if (!ble_console_init()) {
    return false;
  }

  if (!ble_wait_until_ready()) {
    return false;
  }

  // Prodtest has no use for a bond that survived a power cycle, and a full
  // bond table would refuse the very pairing needed to clear it.
  prodtest_ble_erase_bonds(NULL);

  ble_set_enabled(true);
  ble_set_static_mac(true);

  // Per-unit advertising name, e.g. "T3W1 PT A1B2C3"; fits BLE_ADV_NAME_LEN.
  // The suffix is the start of SHA-256 over the whole CPU id, so every bit of
  // the id contributes and the name does not leak the id itself.
  cpuid_t cpuid = {0};
  cpuid_get(&cpuid);
  uint8_t digest[SHA256_DIGEST_LENGTH] = {0};
  sha256_Raw((const uint8_t*)&cpuid.id, sizeof(cpuid.id), digest);

  int name_len = snprintf_(g_console_adv_name, sizeof(g_console_adv_name),
                           "%s PT %02X%02X%02X", MODEL_INTERNAL_NAME, digest[0],
                           digest[1], digest[2]);
  if (name_len < 0) {
    return false;
  }
  if ((size_t)name_len > BLE_ADV_NAME_LEN) {
    name_len = BLE_ADV_NAME_LEN;
  }
  g_console_adv_name_len = name_len;

  // Pairing mode is kept up by prodtest_ble_console_tick() from the main loop;
  // this only gets it started.
  return ble_enter_pairing_mode((const uint8_t*)g_console_adv_name,
                                g_console_adv_name_len);
}

static void prodtest_ble_console_stats(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  ble_console_stats_t st = {0};
  ble_console_get_stats(&st);

  cli_ok(cli,
         "tx=%lu credits=%lu timeouts=%lu failed=%lu rx=%lu rx-dropped=%lu",
         (unsigned long)st.tx_packets, (unsigned long)st.tx_credits,
         (unsigned long)st.tx_timeouts, (unsigned long)st.tx_failed,
         (unsigned long)st.rx_packets, (unsigned long)st.rx_dropped);
}
#endif  // USE_BLE_CONSOLE

static void prodtest_ble_adv_start(cli_t* cli) {
  const char* name = cli_arg(cli, "name");

  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  uint16_t name_len =
      strlen(name) > BLE_ADV_NAME_LEN ? BLE_ADV_NAME_LEN : strlen(name);

  ble_set_static_mac(true);
  if (!ble_enter_pairing_mode((const uint8_t*)name, name_len)) {
    cli_error(cli, PRODTEST_ERR_BLE_ENTER_PAIRING_MODE,
              "Could not start advertising.");
    return;
  }

  uint32_t timeout = ticks_timeout(1000);

  bool result = false;
  while (!ticks_expired(timeout)) {
    ble_state_t state = {0};
    ble_get_state(&state);

    if (state.pairing) {
      result = true;
      break;
    }
  }

  if (!result) {
    cli_error(cli, PRODTEST_ERR_BLE_ADV_START_TIMEOUT,
              "Could not start advertising.");
    return;
  }

  cli_trace(cli, "Advertising started.");
  cli_ok(cli, "");
}

static void prodtest_ble_adv_stop(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  if (!ble_switch_off()) {
    cli_error(cli, PRODTEST_ERR_BLE_SWITCH_OFF, "Could not stop advertising.");
    return;
  }

  uint32_t timeout = ticks_timeout(1000);

  bool result = false;
  while (!ticks_expired(timeout)) {
    ble_state_t state = {0};
    ble_get_state(&state);

    if (!state.pairing && !state.connectable) {
      result = true;
      break;
    }
  }

  if (!result) {
    cli_error(cli, PRODTEST_ERR_BLE_ADV_STOP_TIMEOUT,
              "Could not stop advertising.");
    return;
  }

  cli_trace(cli, "Advertising stopped.");
  cli_ok(cli, "");
}

static void prodtest_ble_info(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  bt_le_addr_t mac = {0};

  if (!ble_get_mac(&mac)) {
    cli_error(cli, PRODTEST_ERR_BLE_MAC_READ, "Could not read MAC.");
    return;
  }

  cli_trace(cli, "MAC: %02x:%02x:%02x:%02x:%02x:%02x", mac.addr[5], mac.addr[4],
            mac.addr[3], mac.addr[2], mac.addr[1], mac.addr[0]);
  cli_ok(cli, "");
}

bool prodtest_ble_erase_bonds(cli_t* cli) {
  ble_state_t state = {0};
  ble_erase_bonds();

  uint32_t timeout = ticks_timeout(100);

  while (!ticks_expired(timeout)) {
    ble_get_state(&state);
    if (state.peer_count == 0 && state.state_known) {
      return true;
    }
  }

  return false;
}

static void prodtest_ble_erase_bonds_cmd(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  ble_state_t state = {0};

  ble_get_state(&state);

  if (!state.state_known) {
    cli_error(cli, PRODTEST_ERR_BLE_STATE_UNKNOWN, "BLE state unknown.");
  }

  if (state.peer_count == 0) {
    cli_ok(cli, "No bonds to erase.");
    return;
  }

  if (!prodtest_ble_erase_bonds(cli)) {
    cli_error(cli, PRODTEST_ERR_BLE_BONDS_ERASE, "Could not erase bonds.");
  }

  cli_trace(cli, "Erased %d bonds.", state.peer_count);
  cli_ok(cli, "");
}

static void prodtest_ble_get_bonds(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  bt_le_addr_t bonds[BLE_MAX_BONDS];

  uint8_t cnt = ble_get_bond_list(bonds, BLE_MAX_BONDS);

  cli_trace(cli, "Got %d bonds.", cnt);

  for (uint8_t i = 0; i < cnt; i++) {
    cli_trace(cli, "Bond %d: %02x:%02x:%02x:%02x:%02x:%02x", i + 1,
              bonds[i].addr[5], bonds[i].addr[4], bonds[i].addr[3],
              bonds[i].addr[2], bonds[i].addr[1], bonds[i].addr[0]);
  }

  cli_ok(cli, "");
}

static void prodtest_ble_unpair(cli_t* cli) {
  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  uint32_t index;

  if (!cli_arg_uint32(cli, "index", &index)) {
    cli_error(cli, PRODTEST_ERR_BLE_UNPAIR_INDEX_PARSE, "Invalid index.");
    return;
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  bt_le_addr_t bonds[BLE_MAX_BONDS];
  uint8_t cnt = ble_get_bond_list(bonds, BLE_MAX_BONDS);

  if (index > cnt || index < 1) {
    cli_error(cli, PRODTEST_ERR_BLE_UNPAIR_INDEX_RANGE, "Invalid index.");
    return;
  }

  bt_le_addr_t* addr = &bonds[index - 1];
  if (!ble_unpair(addr)) {
    cli_error(cli, PRODTEST_ERR_BLE_UNPAIR, "Could not unpair.");
    return;
  }

  cli_trace(cli, "Unpaired.");
  cli_ok(cli, "");
}

// Blocks until the operator sends 'y'/'n' (case-insensitive) over the CLI or
// the command is aborted. Returns true on confirmation, false on rejection or
// abort.
static bool prodtest_ble_wait_confirmation(cli_t* cli) {
  while (!cli_aborted(cli)) {
    char ch = 0;
    if (cli->read(cli->callback_context, &ch, 1) == 1) {
      if (ch == 'y' || ch == 'Y') {
        return true;
      }
      if (ch == 'n' || ch == 'N') {
        return false;
      }
    }
  }

  return false;
}

// Applies the requested advertising mode and traces the outcome.
static void prodtest_ble_apply_mode(cli_t* cli, ble_mode_t mode,
                                    const uint8_t* name, size_t name_len) {
  switch (mode) {
    case BLE_MODE_PAIRING:
      cli_trace(cli, ble_enter_pairing_mode(name, name_len)
                         ? "Pairing mode."
                         : "Could not enter pairing mode.");
      break;

    case BLE_MODE_CONNECTABLE:
      cli_trace(cli, ble_switch_on() ? "Connectable mode."
                                     : "Could not enter connectable mode.");
      break;

    case BLE_MODE_OFF:
    default:
      cli_trace(cli, ble_switch_off() ? "Advertising off."
                                      : "Could not switch off advertising.");
      break;
  }
}

static void prodtest_ble_monitor(cli_t* cli) {
  const char* name = cli_arg(cli, "name");

  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  if (strlen(name) == 0) {
    name = "Trezor BLE";
  }

  if (!ensure_ble_init(cli)) {
    return;
  }

  uint16_t name_len =
      strlen(name) > BLE_ADV_NAME_LEN ? BLE_ADV_NAME_LEN : strlen(name);

  ble_set_static_mac(true);
  if (!ble_enter_pairing_mode((const uint8_t*)name, name_len)) {
    cli_error(cli, PRODTEST_ERR_BLE_MONITOR_ENTER_PAIRING_MODE,
              "Could not start advertising.");
    return;
  }

  // Take over event handling from the periodic timer so pairing requests are
  // confirmed manually instead of being auto-accepted.
  g_ble_monitor_active = true;

  char adv_name[BLE_ADV_NAME_LEN + 1] = {0};
  ble_get_advertising_name(adv_name, sizeof(adv_name));

  // Mode advertising is (re)started with; starts in pairing mode (above).
  ble_mode_t mode = BLE_MODE_PAIRING;

  cli_trace(cli, "Advertising as '%s'.", adv_name);
  cli_trace(cli, "Monitoring BLE events. Controls:");
  cli_trace(cli,
            "  p = pairing mode, c = connectable mode, o = advertising off");
  cli_trace(cli, "  CTRL+C = stop");

  while (!cli_aborted(cli)) {
    // Handle operator mode-change commands.
    char ch = 0;
    if (cli->read(cli->callback_context, &ch, 1) == 1) {
      switch (ch) {
        case 'p':
        case 'P':
          mode = BLE_MODE_PAIRING;
          prodtest_ble_apply_mode(cli, mode, (const uint8_t*)name, name_len);
          break;
        case 'c':
        case 'C':
          mode = BLE_MODE_CONNECTABLE;
          prodtest_ble_apply_mode(cli, mode, (const uint8_t*)name, name_len);
          break;
        case 'o':
        case 'O':
          mode = BLE_MODE_OFF;
          prodtest_ble_apply_mode(cli, mode, (const uint8_t*)name, name_len);
          break;
        default:
          break;
      }
    }

    ble_event_t e = {0};
    if (!ble_get_event(&e)) {
      continue;
    }

    switch (e.type) {
      case BLE_CONNECTED:
        cli_trace(cli, "Connected.");
        break;

      case BLE_DISCONNECTED:
        cli_trace(cli, "Disconnected.");
        // Advertising stops on disconnect, restart it in the selected mode.
        if (mode != BLE_MODE_OFF) {
          prodtest_ble_apply_mode(cli, mode, (const uint8_t*)name, name_len);
        }
        break;

      case BLE_CONNECTION_CHANGED:
        cli_trace(cli, "Connection changed.");
        break;

      case BLE_PAIRING_REQUEST:
        cli_trace(cli, "Pairing requested, code: %.*s", BLE_PAIRING_CODE_LEN,
                  (const char*)e.data);
        cli_trace(cli, "Confirm pairing? [y/n]");

        if (prodtest_ble_wait_confirmation(cli)) {
          ble_allow_pairing(e.data);
          cli_trace(cli, "Pairing confirmed.");
        } else if (!cli_aborted(cli)) {
          ble_reject_pairing();
          cli_trace(cli, "Pairing rejected.");
        }
        break;

      case BLE_PAIRING_COMPLETED:
        cli_trace(cli, "Pairing completed.");
        break;

      case BLE_PAIRING_CANCELLED:
        cli_trace(cli, "Pairing cancelled.");
        break;

      case BLE_PAIRING_NOT_NEEDED:
        cli_trace(cli, "Pairing not needed.");
        break;

      default:
        break;
    }
  }

  g_ble_monitor_active = false;

  // Stop advertising and disconnect.
  ble_switch_off();

  cli_trace(cli, "Monitoring stopped.");
  cli_ok(cli, "");
}

static void prodtest_ble_radio_test_cmd(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

#ifndef TREZOR_EMULATOR
  // Ask the nRF to reboot into its radio test. Must happen before
  // ble_deinit(), which stops the link to the nRF.
  if (!nrf_test_reboot_to_test_mode(NRF_TEST_MODE_RADIO_TEST)) {
    cli_error(cli, PRODTEST_ERR_NRF_TEST_MODE,
              "Failed to switch the nRF to radio test mode.");
    return;
  }

  // Deinitialize BLE module
  ble_deinit();

  /* Enable clock for USART1 */
  __HAL_RCC_USART3_FORCE_RESET();
  __HAL_RCC_USART3_RELEASE_RESET();
  __HAL_RCC_USART3_CLK_ENABLE();

  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();
  __HAL_RCC_GPIOD_CLK_ENABLE();
  __HAL_RCC_GPIOG_CLK_ENABLE();

  GPIO_InitTypeDef GPIO_InitStruct = {0};

  // NRF Reset pin, kept released while the radio test runs
  HAL_GPIO_WritePin(GPIOG, GPIO_PIN_0, GPIO_PIN_SET);
  GPIO_InitStruct.Pin = GPIO_PIN_0;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_HIGH;
  HAL_GPIO_Init(GPIOG, &GPIO_InitStruct);

  // UART PINS
  GPIO_InitStruct.Mode = GPIO_MODE_AF_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Alternate = GPIO_AF7_USART3;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;

  GPIO_InitStruct.Pin = GPIO_PIN_5;
  HAL_GPIO_Init(GPIOA, &GPIO_InitStruct);
  GPIO_InitStruct.Pin = GPIO_PIN_10 | GPIO_PIN_1;
  HAL_GPIO_Init(GPIOB, &GPIO_InitStruct);
  GPIO_InitStruct.Pin = GPIO_PIN_11;
  HAL_GPIO_Init(GPIOD, &GPIO_InitStruct);

  UART_HandleTypeDef huart = {0};
  huart.Init.Mode = UART_MODE_TX_RX;
  huart.Init.BaudRate = 1000000;
  huart.Init.HwFlowCtl = UART_HWCONTROL_RTS_CTS;
  huart.Init.OverSampling = UART_OVERSAMPLING_16;
  huart.Init.Parity = UART_PARITY_NONE;
  huart.Init.StopBits = UART_STOPBITS_1;
  huart.Init.WordLength = UART_WORDLENGTH_8B;
  huart.Instance = USART3;

  uint8_t cmd_line_byte;
  uint8_t nrf_byte;

  // Initialize UART
  if (HAL_UART_Init(&huart) != HAL_OK) {
    cli_error(cli, PRODTEST_ERR_BLE_UART_INIT, "Could not initialize UART.");
    return;
  }

  cli_trace(cli, "nRF radio test shell, press Enter for a prompt.");

  while (true) {
    if (cli_aborted(cli)) {
      cli_trace(cli, "Aborted.");
      break;
    }

    // Read byte from the command line and pass it to NRF UART;
    if (syshandle_read(SYSHANDLE_USB_VCP, &cmd_line_byte, 1) > 0) {
      HAL_UART_Transmit(&huart, &cmd_line_byte, 1, 100);
    }

    // Read byte from the NRF UART and pass it to command line;
    if (HAL_UART_Receive(&huart, &nrf_byte, 1, 10) == HAL_OK) {
      cli->write(cli, (const char*)&nrf_byte, 1);
    }
  }

  HAL_UART_DeInit(&huart);
  __HAL_RCC_USART3_CLK_DISABLE();

  // Leave the radio test: the request is one-shot, so a reset boots the
  // gateway again.
  HAL_GPIO_WritePin(GPIOG, GPIO_PIN_0, GPIO_PIN_RESET);
  systick_delay_ms(50);
  HAL_GPIO_WritePin(GPIOG, GPIO_PIN_0, GPIO_PIN_SET);

  ble_init();  // Reinitialize BLE module
#endif         // TREZOR_EMULATOR

  cli_ok(cli, "");
}

void dtm_rx_callback(uint8_t byte) {
  syshandle_write(SYSHANDLE_USB_VCP, &byte, sizeof(byte));
}

void prodtest_ble_direct_test_mode_cmd(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

#ifndef TREZOR_EMULATOR
  uint8_t cmd_line_byte;

  // Reset NRF
  HAL_GPIO_WritePin(GPIOG, GPIO_PIN_0, GPIO_PIN_RESET);
  HAL_GPIO_WritePin(GPIOG, GPIO_PIN_0, GPIO_PIN_SET);

  nrf_set_dtm_mode(true, dtm_rx_callback);

  while (true) {
    // todo so far this interferes with DTM communication
    //  so not used, but we should find a way to exit without hard reset
    // if(cli_aborted(cli)){
    //   cli_trace(cli, "Aborted.");
    //   break;
    // }

    // Read byte from the command line and pass it to NRF UART;
    if (syshandle_read(SYSHANDLE_USB_VCP, &cmd_line_byte, 1) > 0) {
      nrf_dtm_send_data(&cmd_line_byte, 1);
    }
  }

  nrf_set_dtm_mode(false, NULL);

#endif  // TREZOR_EMULATOR

  cli_ok(cli, "");
}

// clang-format off

PRODTEST_CLI_CMD(
  .name = "ble-adv-start",
  .func = prodtest_ble_adv_start,
  .info = "Start BLE advertising",
  .args = "<name>"
);

PRODTEST_CLI_CMD(
  .name = "ble-adv-stop",
  .func = prodtest_ble_adv_stop,
  .info = "Stop BLE advertising",
  .args = "<name>"
);

PRODTEST_CLI_CMD(
  .name = "ble-info",
  .func = prodtest_ble_info,
  .info = "Get BLE information",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "ble-erase-bonds",
  .func = prodtest_ble_erase_bonds_cmd,
  .info = "Erase all BLE bonds",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "ble-get-bonds",
  .func = prodtest_ble_get_bonds,
  .info = "Get list of current bonds",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "ble-unpair",
  .func = prodtest_ble_unpair,
  .info = "Unpair device on given index. Use ble-get-bonds to get the index",
  .args = "<index>"
);

PRODTEST_CLI_CMD(
  .name = "ble-monitor",
  .func = prodtest_ble_monitor,
  .info = "Advertise and monitor BLE events (connect/disconnect/pairing), confirming pairing requests interactively. Press CTRL+C to stop",
  .args = "[<name>]"
);


PRODTEST_CLI_CMD(
  .name = "ble-radio-test",
  .func = prodtest_ble_radio_test_cmd,
  .info = "Proxy data between the USB VCP and the nRF over UART to support the Radio Test CLI.",
  .args = ""
  );

PRODTEST_CLI_CMD(
  .name = "ble-direct-test-mode",
  .func = prodtest_ble_direct_test_mode_cmd,
  .info = "Proxy data between the USB VCP and the nRF over UART in direct test mode.",
  .args = ""
);

#ifdef USE_BLE_CONSOLE
PRODTEST_CLI_CMD(
  .name = "ble-console-stats",
  .func = prodtest_ble_console_stats,
  .info = "Report BLE console link counters (packets, credits, timeouts, drops)",
  .args = ""
);
#endif

#endif
