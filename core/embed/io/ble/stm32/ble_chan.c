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

#include <io/ble.h>
#include <io/ble_chan.h>
#include <io/nrf.h>
#include <io/tsqueue.h>
#include <sys/irq.h>
#include <sys/systick.h>

void ble_chan_rx(ble_chan_t *chan, const uint8_t *data, uint32_t len) {
  if (!chan->initialized) {
    return;
  }

  if (len == 0) {
    // TX credit: the packet in flight has left the nRF (sent or dropped, or
    // the link was lost).
    chan->tx_pending = false;
    chan->stats.tx_credits++;
    return;
  }

  if (len > BLE_CHAN_PACKET_SIZE) {
    chan->stats.rx_dropped++;
    return;
  }

  if (chan->intr_cb != NULL) {
    for (uint32_t i = 0; i < len; i++) {
      if (data[i] == chan->intr_byte) {
        chan->intr_cb();
        break;
      }
    }
  }

  // Drops the packet when the queue is full; the counters tell.
  if (tsqueue_enqueue(&chan->rx_queue, data, len, NULL)) {
    chan->stats.rx_packets++;
  } else {
    chan->stats.rx_dropped++;
  }
}

// Interrupt context: the packet handed to nrf_send_msg has left the inter-MCU
// queue. It stays in flight until the nRF credits it back; only a failed
// transfer releases it here.
static void ble_chan_tx_done(nrf_status_t status, void *context) {
  ble_chan_t *chan = (ble_chan_t *)context;
  if (status != NRF_STATUS_OK) {
    chan->tx_pending = false;
    chan->stats.tx_failed++;
  }
}

bool ble_chan_init(ble_chan_t *chan, nrf_service_id_t service_id,
                   nrf_rx_callback_t rx) {
  if (chan->initialized) {
    return true;
  }

  memset(chan, 0, sizeof(*chan));
  chan->service_id = service_id;

  tsqueue_init(&chan->rx_queue, chan->rx_queue_entries,
               (uint8_t *)chan->rx_queue_buffers, BLE_CHAN_PACKET_SIZE,
               BLE_CHAN_RX_QUEUE_LEN);

  if (!nrf_register_listener(service_id, rx)) {
    memset(chan, 0, sizeof(*chan));
    return false;
  }

  chan->initialized = true;
  return true;
}

void ble_chan_deinit(ble_chan_t *chan) {
  if (!chan->initialized) {
    return;
  }

  nrf_unregister_listener(chan->service_id);
  tsqueue_reset(&chan->rx_queue);

  memset(chan, 0, sizeof(*chan));
}

void ble_chan_set_intr(ble_chan_t *chan, uint8_t byte,
                       ble_chan_intr_cb_t callback) {
  irq_key_t key = irq_lock();
  chan->intr_byte = byte;
  chan->intr_cb = callback;
  irq_unlock(key);
}

void ble_chan_get_stats(const ble_chan_t *chan, ble_chan_stats_t *stats) {
  irq_key_t key = irq_lock();
  *stats = chan->stats;
  irq_unlock(key);
}

bool ble_chan_can_read(const ble_chan_t *chan) {
  if (!chan->initialized) {
    return false;
  }

  irq_key_t key = irq_lock();
  bool can_read = !tsqueue_empty((tsqueue_t *)&chan->rx_queue);
  irq_unlock(key);

  return can_read;
}

uint32_t ble_chan_read(ble_chan_t *chan, uint8_t *data, uint16_t max_len) {
  if (!chan->initialized) {
    return 0;
  }

  if (max_len < BLE_CHAN_PACKET_SIZE) {
    // The packet would not fit; leave it in the queue rather than truncate it.
    return 0;
  }

  uint16_t read_len = 0;

  irq_key_t key = irq_lock();
  bool ok = tsqueue_dequeue(&chan->rx_queue, data, max_len, &read_len, NULL);
  irq_unlock(key);

  return ok ? read_len : 0;
}

bool ble_chan_can_write(ble_chan_t *chan) {
  if (!chan->initialized) {
    return false;
  }

  if (chan->tx_pending) {
    if (!ticks_expired(chan->tx_deadline)) {
      return false;
    }
    // No credit came back; assume the packet is lost and move on.
    chan->tx_pending = false;
    chan->stats.tx_timeouts++;
  }

  // Without a connected host the nRF would drop the packet anyway; do not
  // spend inter-MCU bandwidth on it.
  ble_state_t state = {0};
  ble_get_state(&state);

  return state.connected;
}

bool ble_chan_write(ble_chan_t *chan, const uint8_t *data, uint16_t len) {
  if (len == 0 || len > BLE_CHAN_PACKET_SIZE) {
    return false;
  }

  if (!ble_chan_can_write(chan)) {
    return false;
  }

  chan->tx_pending = true;
  chan->tx_deadline = ticks_timeout(BLE_CHAN_TX_CREDIT_TIMEOUT_MS);

  if (!nrf_send_msg(chan->service_id, data, len, ble_chan_tx_done, chan)) {
    chan->tx_pending = false;
    chan->stats.tx_failed++;
    return false;
  }

  chan->stats.tx_packets++;
  return true;
}

#endif  // KERNEL_MODE
