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

  if (len < BLE_CHAN_FRAME_HEADER_SIZE) {
    return;
  }

  uint8_t type = data[0];
  data += BLE_CHAN_FRAME_HEADER_SIZE;
  len -= BLE_CHAN_FRAME_HEADER_SIZE;

  if (type == BLE_CHAN_FRAME_CREDIT) {
    // The nRF is done with the packet whose sequence number it returns. Only
    // the packet in flight is waiting; a credit for any other one is late,
    // for a packet that already timed out, and is ignored.
    if (len == 1 && chan->tx_pending && data[0] == chan->tx_seq) {
      chan->tx_pending = false;
    }
    return;
  }

  if (type != BLE_CHAN_FRAME_DATA || len == 0 || len > BLE_CHAN_PACKET_SIZE) {
    return;
  }

  // Report the interrupt byte right away, not when the packet is read
  if (chan->intr_cb != NULL) {
    for (uint32_t i = 0; i < len; i++) {
      if (data[i] == chan->intr_byte) {
        chan->intr_cb();
        break;
      }
    }
  }

  // If the queue is full, the packet is dropped
  tsqueue_enqueue(&chan->rx_queue, data, len, NULL);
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
    // The packet might not fit; leave it queued rather than cut it short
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

  irq_key_t key = irq_lock();
  if (chan->tx_pending && ticks_expired(chan->tx_deadline)) {
    // The credit did not arrive in time. If it still arrives, its sequence
    // number will not match the next packet's, so it is ignored.
    chan->tx_pending = false;
  }
  bool pending = chan->tx_pending;
  irq_unlock(key);

  if (pending) {
    return false;
  }

  // With no host connected the nRF would only drop the packet, so don't send
  // it over the STM32-nRF link at all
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

  // Start waiting for this packet's credit, under a new sequence number
  irq_key_t key = irq_lock();
  chan->tx_seq++;
  chan->tx_pending = true;
  chan->tx_deadline = ticks_timeout(BLE_CHAN_TX_CREDIT_TIMEOUT_MS);
  uint8_t seq = chan->tx_seq;
  irq_unlock(key);

  uint8_t frame[BLE_CHAN_FRAME_HEADER_SIZE + BLE_CHAN_PACKET_SIZE];
  frame[0] = seq;
  memcpy(&frame[BLE_CHAN_FRAME_HEADER_SIZE], data, len);

  // No completion callback: if the transfer fails, no credit comes and the
  // timeout ends the wait. Ending it on the failure instead would need to know
  // which packet failed, and a late report for an earlier one would end the
  // wait for this one.
  if (!nrf_send_msg(chan->service_id, frame, BLE_CHAN_FRAME_HEADER_SIZE + len,
                    NULL, NULL)) {
    chan->tx_pending = false;
    return false;
  }

  return true;
}

#endif  // KERNEL_MODE
