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

#include <trezor_types.h>

#include <io/nrf.h>
#include <io/tsqueue.h>

/**
 * BLE packet channel
 *
 * A two-way packet pipe between the STM32 and the connected BLE host, separate
 * from the wire protocol (`ble_read()`/`ble_write()`). It has its own GATT
 * service on the nRF and its own service id on the STM32-nRF link, so its
 * traffic never mixes with wire-protocol traffic.
 *
 * This file is the shared implementation. A specific channel, such as the
 * console in `ble_console.h`, embeds one `ble_chan_t` and wraps it in its own
 * API; code that uses the channel includes that header, not this one.
 *
 * Packets
 *
 * A packet is 1..BLE_CHAN_PACKET_SIZE bytes and is delivered with its real
 * length. No function blocks. Incoming packets wait in a queue until they are
 * read; when the queue is full, new ones are dropped.
 *
 * Flow control
 *
 * At most one outgoing packet is in flight. Once the nRF is done with a packet
 * (sent it over the air, or had to drop it), it replies with a credit for it.
 * Until the credit arrives, ble_chan_can_write() returns false. This stops the
 * STM32 from sending faster than the BLE link can carry, and from filling up
 * the STM32-nRF link that the wire protocol shares.
 *
 * If no credit arrives within BLE_CHAN_TX_CREDIT_TIMEOUT_MS, the packet is
 * considered done and the next one may be sent. Its credit can still arrive
 * later, or never (the nRF can fail to send it, or reset). To tell a late
 * credit from the credit for the next packet, every packet carries a sequence
 * number and the nRF returns it in the credit; a credit for any packet other
 * than the one in flight is ignored.
 *
 * Frames on the STM32-nRF link
 *
 * Every frame on the channel's service id starts with one header byte:
 * - STM32 -> nRF: the packet's sequence number, then the payload.
 * - nRF -> STM32: the frame type. BLE_CHAN_FRAME_DATA is followed by a
 *   payload from the host, BLE_CHAN_FRAME_CREDIT by the sequence number of
 *   the packet it answers.
 */

/** Maximum packet size in bytes, in both directions. */
#define BLE_CHAN_PACKET_SIZE 244

/** Number of incoming packets that can wait to be read. */
#define BLE_CHAN_RX_QUEUE_LEN 16

/** How long to wait for a credit before considering the packet done. */
#define BLE_CHAN_TX_CREDIT_TIMEOUT_MS 1000

/** Size of the header byte that starts every frame on the STM32-nRF link. */
#define BLE_CHAN_FRAME_HEADER_SIZE 1

/** nRF -> STM32 frame types (the header byte). */
#define BLE_CHAN_FRAME_DATA 0x00
#define BLE_CHAN_FRAME_CREDIT 0x01

/** Called in interrupt context when the interrupt byte arrives. */
typedef void (*ble_chan_intr_cb_t)(void);

/**
 * Channel state. The specific channel's driver embeds it; nothing else should
 * touch it directly.
 */
typedef struct {
  bool initialized;

  /** Service id of the channel on the STM32-nRF link */
  nrf_service_id_t service_id;

  /** Incoming packets waiting to be read */
  uint8_t rx_queue_buffers[BLE_CHAN_RX_QUEUE_LEN][BLE_CHAN_PACKET_SIZE];
  tsqueue_entry_t rx_queue_entries[BLE_CHAN_RX_QUEUE_LEN];
  tsqueue_t rx_queue;

  /** A packet was sent and its credit has not arrived yet */
  bool tx_pending;
  /** Tick (ms) at which to stop waiting for the pending packet's credit */
  uint32_t tx_deadline;
  /** Sequence number of the last packet sent; only its credit counts */
  uint8_t tx_seq;

  /** Byte that triggers `intr_cb` when it appears in incoming data */
  uint8_t intr_byte;
  ble_chan_intr_cb_t intr_cb;
} ble_chan_t;

/**
 * @brief Initializes a channel and starts listening on `service_id`
 *
 * `rx` is called in interrupt context for every frame the nRF sends on
 * `service_id`, and must pass it on to ble_chan_rx() for this channel. This
 * extra function is needed because the nRF driver's listener gets no context
 * pointer. Polling (the channel's system handle) is not set up here; the
 * specific channel registers it in ble_poll.c.
 *
 * Has no effect if the channel is already initialized.
 *
 * @return true on success; on failure nothing stays registered
 */
bool ble_chan_init(ble_chan_t *chan, nrf_service_id_t service_id,
                   nrf_rx_callback_t rx);

/**
 * @brief Stops listening and resets the channel, discarding queued packets
 *
 * Has no effect if the channel is not initialized.
 */
void ble_chan_deinit(ble_chan_t *chan);

/**
 * @brief Handles one frame received from the nRF on the channel's service id
 *
 * A credit frame ends the wait for the packet it answers; a data frame is an
 * incoming packet and is queued for reading. Called in interrupt context, from
 * the `rx` function passed to ble_chan_init().
 */
void ble_chan_rx(ble_chan_t *chan, const uint8_t *data, uint32_t len);

/**
 * @brief Sets the interrupt byte
 *
 * Whenever `byte` appears in incoming data, `callback` is called in interrupt
 * context, before the packet is queued. The byte stays in the data. Pass NULL
 * as `callback` to disable.
 */
void ble_chan_set_intr(ble_chan_t *chan, uint8_t byte,
                       ble_chan_intr_cb_t callback);

/** @brief Returns true if an incoming packet is waiting to be read */
bool ble_chan_can_read(const ble_chan_t *chan);

/**
 * @brief Reads one incoming packet
 *
 * `max_len` must be at least BLE_CHAN_PACKET_SIZE, otherwise nothing is read
 * and the packet stays queued.
 *
 * @return Number of bytes read, 0 if no packet was waiting
 */
uint32_t ble_chan_read(ble_chan_t *chan, uint8_t *data, uint16_t max_len);

/**
 * @brief Returns true if a packet can be sent now
 *
 * That is when a host is connected and the previous packet is no longer
 * waiting for its credit. If the previous packet has waited longer than
 * BLE_CHAN_TX_CREDIT_TIMEOUT_MS, this call gives up on it.
 */
bool ble_chan_can_write(ble_chan_t *chan);

/**
 * @brief Sends one packet of 1..BLE_CHAN_PACKET_SIZE bytes
 *
 * @return true if the packet was handed to the STM32-nRF link; false if it
 *         cannot be sent now (no host connected, the previous packet is still
 *         waiting for its credit, or the link refused it). After false, retry
 *         once ble_chan_can_write() returns true.
 */
bool ble_chan_write(ble_chan_t *chan, const uint8_t *data, uint16_t len);
