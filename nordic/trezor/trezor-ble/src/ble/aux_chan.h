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

#pragma once

// Auxiliary GATT channel: the machinery shared by the services that carry an
// opaque packet stream between the STM32 and a bonded host next to the
// wire-protocol service, each on its own inter-MCU service id: the console
// (console.c) and the debuglink (debug.c).
//
// Both characteristics are variable-length up to AUX_CHAN_PACKET_SIZE. The
// SPI frame stays fixed-size and carries the real length in its header, so
// nothing here pads anything. Unlike the wire-protocol service there is no
// peer-address prefix: there is a single connection and the channels have no
// per-peer semantics. An empty GATT write is discarded.
//
// On the inter-MCU link every frame starts with one header byte:
// - STM32 -> nRF: the packet's sequence number, then the payload.
// - nRF -> STM32: the frame type. A data frame (0x00) is followed by a payload
//   from the host; a credit (0x01) by the sequence number it answers.
//
// Flow control: the STM32 keeps one packet per channel in flight and waits
// for its credit before sending the next. The nRF sends the credit once the
// notification has left (or once the packet had to be dropped, or the link
// carrying it was lost), so the STM32 can never outrun the air interface and
// fill the heap-backed FIFO. The STM32 gives a packet up if its credit takes
// too long; the sequence number lets it tell a late credit for such a packet
// from the credit of the one it sent next.
//
// Each channel exists only while the STM32 asks for it: the advertising-on
// command carries one enable bit per channel, set by STM32 builds that route
// the channel (prodtest, debug builds) and clear in production firmware. The
// service is registered on a rising edge and unregistered on a falling one
// (bt_gatt_service_register/unregister, hence BT_GATT_DYNAMIC_DB), so a
// disabled channel is not in the attribute table at all: nothing to discover,
// no handle to write. The state outlives the advertising that set it, since
// the connection does too. Frames from the STM32 on a disabled channel are
// dropped and credited back.

#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/kernel.h>

#include <trz_comm/trz_comm.h>

// Largest payload in either direction. Bounded by the ATT MTU on the air side
// (CONFIG_BT_L2CAP_TX_MTU - 3) and by the inter-MCU frame on the other.
#define AUX_CHAN_PACKET_SIZE BLE_TX_PACKET_SIZE

// Mutable part of a channel, owned by the instance file.
typedef struct {
  bool enabled;  // service registered
  // Nonzero while the packet in flight owes the STM32 its credit: the token
  // its last notification carries to the sent callback, with the packet's
  // sequence number in the low byte. Whichever of that callback and a link
  // drop clears it sends the credit, so exactly once.
  atomic_t credit_token;
  atomic_val_t last_token;  // write thread only
} aux_chan_state_t;

// A channel instance; the instance file owns the attribute table, the
// service, the thread and the callbacks, and fills this descriptor.
typedef struct {
  const char *name;  // for logs
  nrf_service_id_t service_id;
  struct bt_gatt_service *svc;
  const struct bt_gatt_attr *tx_attr;  // TX characteristic value attribute
  bt_gatt_complete_func_t on_sent;     // instance trampoline to aux_chan_sent
  struct k_sem *ready;                 // given once the thread may run
  aux_chan_state_t *state;
  // Byte stream (true): a packet larger than one notification is split.
  // Packet channel (false): a packet is one notification or is dropped.
  bool stream;
} aux_chan_t;

// Releases the write thread; the service stays unregistered until enabled.
void aux_chan_init(const aux_chan_t *chan);

// Registers or unregisters the service; no-op when already in that state.
// Not fatal to the caller: the wire protocol works without the channel.
int aux_chan_set_enabled(const aux_chan_t *chan, bool enable);

// True while the service is registered.
bool aux_chan_is_enabled(const aux_chan_t *chan);

// Host -> STM32: forwards exactly `len` bytes on the channel's service id.
// Returns `len` for the GATT write callback.
ssize_t aux_chan_on_receive(const aux_chan_t *chan, const void *buf,
                            uint16_t len);

// Notification-sent callback body: credits the STM32 for the packet whose
// token is `user_data`, unless a link drop has already.
void aux_chan_sent(const aux_chan_t *chan, void *user_data);

// Disconnected callback body: the stack drops queued notifications without
// calling their sent callback, so credit the packet in flight here.
void aux_chan_link_lost(const aux_chan_t *chan);

// STM32 -> host forwarding loop; never returns. Run it from the instance's
// thread.
void aux_chan_write_thread(const aux_chan_t *chan);
