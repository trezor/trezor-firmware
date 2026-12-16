// Interfaces implemented by the application, see trezor_thp.h.

#pragma once

#include <cstddef>
#include <cstdint>

#include "rust/cxx.h"

namespace trezor_thp {

enum class LogLevel : std::uint8_t;

// Packet-oriented connection to the device, e.g. USB or UDP.
//
// Exceptions derived from std::exception are reported by the channel as link
// errors.
class Link {
 public:
  virtual ~Link() = default;

  // Send a packet.
  virtual void write_packet(rust::Slice<const uint8_t> packet) = 0;

  // Receive a packet into `buffer`, which has `packet_len()` bytes, waiting at
  // most `timeout_ms` milliseconds. The timeout is at least 1 ms and at most
  // one hour. Returns the length of the packet, or 0 if the timeout expired.
  virtual std::size_t read_packet(rust::Slice<uint8_t> buffer,
                                  uint32_t timeout_ms) = 0;

  // Length of the packets. Defaults to 64 bytes, the packet length of USB and
  // UDP.
  virtual std::size_t packet_len() const { return 64; }
};

// Receives log messages of the library, see set_logger(). It is called by any
// thread that uses the library, but not concurrently.
class Logger {
 public:
  virtual ~Logger() = default;

  // Log `message`. `target` is the Rust module that logged it. Must not call
  // set_logger().
  virtual void log(LogLevel level, rust::Str target,
                   rust::Str message) const noexcept = 0;
};

}  // namespace trezor_thp
