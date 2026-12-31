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

#include <string.h>

#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "aux_chan.h"
#include "ble_internal.h"

LOG_MODULE_REGISTER(ble_aux_chan);

// Frames on the inter-MCU link start with one header byte (see aux_chan.h):
// the packet's sequence number from the STM32, the frame type towards it.
#define AUX_CHAN_FRAME_HEADER_SIZE 1
#define AUX_CHAN_FRAME_DATA 0x00
#define AUX_CHAN_FRAME_CREDIT 0x01

BUILD_ASSERT(AUX_CHAN_FRAME_HEADER_SIZE + AUX_CHAN_PACKET_SIZE <=
                 PACKET_DATA_SIZE,
             "channel packet must fit an inter-MCU frame");

// How long to keep retrying when the BLE stack is out of TX buffers before
// giving a packet up, across all its notifications. Keeps a struggling link
// from holding a packet, and the STM32 waiting for its credit, for long.
#define AUX_CHAN_NOTIFY_RETRY_MS 10
#define AUX_CHAN_NOTIFY_MAX_WAIT_MS 500

// A notification carries the 1-byte opcode and the 2-byte attribute handle
// next to its payload, all within the connection's ATT MTU.
#define ATT_NOTIFY_HEADER_SIZE 3

// A credit token keeps the packet's sequence number in its low byte, above it
// a counter that makes every token unique and never zero.
#define AUX_CHAN_TOKEN_SEQ(token) ((uint8_t)((token) & 0xFF))

// Tells the STM32 that packet `seq` is done with (sent or dropped).
static void aux_chan_send_credit(const aux_chan_t *chan, uint8_t seq) {
  const uint8_t credit[] = {AUX_CHAN_FRAME_CREDIT, seq};
  if (!trz_comm_send_msg(chan->service_id, credit, sizeof(credit))) {
    LOG_WRN("%s: credit not sent", chan->name);
  }
}

void aux_chan_init(const aux_chan_t *chan) {
  chan->state->enabled = false;
  atomic_clear(&chan->state->credit_token);
  k_sem_give(chan->ready);
}

int aux_chan_set_enabled(const aux_chan_t *chan, bool enable) {
  if (enable == chan->state->enabled) {
    return 0;
  }

  int err = enable ? bt_gatt_service_register(chan->svc)
                   : bt_gatt_service_unregister(chan->svc);

  if (err) {
    LOG_ERR("%s: failed to %sregister service (err: %d)", chan->name,
            enable ? "" : "un", err);
    return err;
  }

  chan->state->enabled = enable;
  LOG_INF("%s: service %sregistered", chan->name, enable ? "" : "un");

  return 0;
}

bool aux_chan_is_enabled(const aux_chan_t *chan) {
  return chan->state->enabled;
}

ssize_t aux_chan_on_receive(const aux_chan_t *chan, const void *buf,
                            uint16_t len) {
  if (len == 0) {
    // Nothing to forward
    return len;
  }

  if (len > AUX_CHAN_PACKET_SIZE) {
    LOG_WRN("%s: write too long (%u bytes), dropping", chan->name, len);
    return len;
  }

  uint8_t frame[AUX_CHAN_FRAME_HEADER_SIZE + AUX_CHAN_PACKET_SIZE];
  frame[0] = AUX_CHAN_FRAME_DATA;
  memcpy(&frame[AUX_CHAN_FRAME_HEADER_SIZE], buf, len);

  if (!trz_comm_send_msg(chan->service_id, frame,
                         AUX_CHAN_FRAME_HEADER_SIZE + len)) {
    LOG_WRN("%s: write not forwarded (%u bytes)", chan->name, len);
  }

  return len;
}

// Sends the credit `token` stands for, unless someone already has.
static void aux_chan_settle(const aux_chan_t *chan, atomic_val_t token) {
  if (atomic_cas(&chan->state->credit_token, token, 0)) {
    aux_chan_send_credit(chan, AUX_CHAN_TOKEN_SEQ(token));
  }
}

void aux_chan_sent(const aux_chan_t *chan, void *user_data) {
  aux_chan_settle(chan, (atomic_val_t)(uintptr_t)user_data);
}

void aux_chan_link_lost(const aux_chan_t *chan) {
  atomic_val_t token = atomic_clear(&chan->state->credit_token);
  if (token != 0) {
    aux_chan_send_credit(chan, AUX_CHAN_TOKEN_SEQ(token));
  }
}

// One notification. -ENOMEM from the stack means the TX buffers are all in
// use (the payload always fits, see aux_chan_send), so wait for them to drain,
// sharing the per-packet budget in `waited_ms`. Zephyr copies the payload, so
// `data` need not outlive the call; `user_data` goes to `func` once sent.
static int aux_chan_notify(const aux_chan_t *chan, struct bt_conn *conn,
                           const uint8_t *data, uint16_t len,
                           bt_gatt_complete_func_t func, void *user_data,
                           int *waited_ms) {
  struct bt_gatt_notify_params params = {
      .attr = chan->tx_attr,
      .data = data,
      .len = len,
      .func = func,
      .user_data = user_data,
  };

  for (;;) {
    int err = bt_gatt_notify_cb(conn, &params);
    if (err != -ENOMEM || *waited_ms >= AUX_CHAN_NOTIFY_MAX_WAIT_MS) {
      return err;
    }
    k_sleep(K_MSEC(AUX_CHAN_NOTIFY_RETRY_MS));
    *waited_ms += AUX_CHAN_NOTIFY_RETRY_MS;
  }
}

// STM32 -> host: sends packet `seq` (`data`, `total` bytes). The stack copies
// each notification's payload, so the caller keeps `data`. Returns 0 once the
// credit is in the hands of the sent callback or a link drop; on failure the
// caller sends it.
//
// A notification holds at most ATT MTU - 3 bytes, and a host that never
// exchanges the MTU stays at the default of 23, so 20 bytes. Stream channels
// (the console) are split into notifications of that size, which the host
// reads as one byte stream. Packet channels (the debuglink, whose host expects
// whole reports) cannot be split: a packet that does not fit is refused.
static int aux_chan_send(const aux_chan_t *chan, struct bt_conn *conn,
                         uint8_t seq, const uint8_t *data, uint16_t total) {
  if (!bt_gatt_is_subscribed(conn, chan->tx_attr, BT_GATT_CCC_NOTIFY)) {
    LOG_DBG("%s: host not subscribed", chan->name);
    return -EINVAL;
  }

  uint16_t mtu = bt_gatt_get_mtu(conn);
  uint16_t max_len =
      mtu > ATT_NOTIFY_HEADER_SIZE ? mtu - ATT_NOTIFY_HEADER_SIZE : 0;

  if (max_len == 0 || (!chan->stream && total > max_len)) {
    LOG_WRN("%s: %u-byte packet does not fit the ATT MTU of %u, dropping",
            chan->name, total, mtu);
    return -EMSGSIZE;
  }

  int waited_ms = 0;
  uint16_t offset = 0;

  while (offset < total) {
    uint16_t len = MIN(max_len, total - offset);
    bool last = offset + len == total;
    atomic_val_t token = 0;

    if (last) {
      // Armed before the call: the callback may run before it returns.
      chan->state->last_token += 0x100;
      if ((chan->state->last_token & ~(atomic_val_t)0xFF) == 0) {
        chan->state->last_token += 0x100;
      }
      token = (chan->state->last_token & ~(atomic_val_t)0xFF) | seq;
      atomic_set(&chan->state->credit_token, token);
    }

    int err = aux_chan_notify(chan, conn, &data[offset], len,
                              last ? chan->on_sent : NULL,
                              (void *)(uintptr_t)token, &waited_ms);
    if (err) {
      // Earlier parts of the packet may already be on their way; the rest is
      // lost, as the console is lossy anyway.
      LOG_WRN("%s: packet not sent at byte %u of %u (err: %d)", chan->name,
              offset, total, err);
      if (last) {
        // Disarm, crediting unless a link drop got there first.
        aux_chan_settle(chan, token);
        return 0;
      }
      return err;
    }
    offset += len;
  }

  return 0;
}

void aux_chan_write_thread(const aux_chan_t *chan) {
  k_sem_take(chan->ready, K_FOREVER);

  for (;;) {
    trz_packet_t *buf = trz_comm_poll_data(chan->service_id);

    if (buf->len < AUX_CHAN_FRAME_HEADER_SIZE) {
      // Without a sequence number there is nothing to credit; the STM32's
      // timeout releases the packet.
      LOG_WRN("%s: empty message, dropping", chan->name);
      k_free(buf);
      continue;
    }

    uint8_t seq = buf->data[0];
    const uint8_t *payload = &buf->data[AUX_CHAN_FRAME_HEADER_SIZE];
    uint16_t len = buf->len - AUX_CHAN_FRAME_HEADER_SIZE;

    if (len == 0 || len > AUX_CHAN_PACKET_SIZE) {
      LOG_WRN("%s: packet of %u bytes, dropping", chan->name, len);
      k_free(buf);
      aux_chan_send_credit(chan, seq);
      continue;
    }

    struct bt_conn *conn = connection_get_current();

    if (conn == NULL || !chan->state->enabled) {
      // Nobody is listening, or the STM32 never asked for this channel: drop
      // it and let the STM32 move on.
      k_free(buf);
      aux_chan_send_credit(chan, seq);
      continue;
    }

    if (aux_chan_send(chan, conn, seq, payload, len) != 0) {
      aux_chan_send_credit(chan, seq);
    }
    k_free(buf);
  }
}
