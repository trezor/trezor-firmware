// Connect to the Trezor emulator over UDP, pair using the code entry method and
// send a Ping.
//
// Usage: host-cli [PORT] [--skip-pairing] [--verbose]
//
// The pairing credential is stored in thp-credentials.txt, so that the next run
// connects without pairing. The file contains the host's private keys, keep it
// secret.

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <vector>

#include "trezor_thp.h"

namespace {

using Bytes = std::vector<uint8_t>;

const char *const CREDENTIALS_FILE = "thp-credentials.txt";

// Message types, see common/protob/messages*.proto.
enum MessageType : uint16_t {
  Ping = 1,
  Success = 2,
  Failure = 3,
  ButtonRequest = 26,
  ButtonAck = 27,
  ThpPairingRequest = 1008,
  ThpPairingRequestApproved = 1009,
  ThpSelectMethod = 1010,
  ThpCredentialRequest = 1016,
  ThpCredentialResponse = 1017,
  ThpEndRequest = 1018,
  ThpEndResponse = 1019,
  ThpCodeEntryCommitment = 1024,
  ThpCodeEntryChallenge = 1025,
  ThpCodeEntryCpaceTrezor = 1026,
  ThpCodeEntryCpaceHostTag = 1027,
  ThpCodeEntrySecret = 1028,
};

// ThpPairingMethod
const uint64_t SKIP_PAIRING = 1;
const uint64_t CODE_ENTRY = 2;

// Just enough protobuf to encode and decode the messages used here.
namespace pb {

void varint(Bytes &out, uint64_t value) {
  while (value >= 0x80) {
    out.push_back(static_cast<uint8_t>(value) | 0x80);
    value >>= 7;
  }
  out.push_back(static_cast<uint8_t>(value));
}

void put_varint(Bytes &out, uint32_t field, uint64_t value) {
  varint(out, field << 3);
  varint(out, value);
}

template <typename Container>
void put_bytes(Bytes &out, uint32_t field, const Container &value) {
  varint(out, field << 3 | 2);
  varint(out, value.size());
  out.insert(out.end(), value.begin(), value.end());
}

// Decoded field: a varint, or bytes of a length-delimited field.
struct Field {
  uint32_t number;
  uint64_t varint;
  Bytes bytes;
};

uint64_t get_varint(const uint8_t *&pos, const uint8_t *end) {
  uint64_t value = 0;
  for (int shift = 0; pos != end && shift < 64; shift += 7) {
    uint8_t byte = *pos++;
    value |= static_cast<uint64_t>(byte & 0x7f) << shift;
    if (!(byte & 0x80)) return value;
  }
  throw std::runtime_error("malformed protobuf message");
}

std::vector<Field> parse(const uint8_t *pos, size_t len) {
  std::vector<Field> fields;
  const uint8_t *end = pos + len;
  while (pos != end) {
    uint64_t key = get_varint(pos, end);
    Field field{static_cast<uint32_t>(key >> 3), 0, {}};
    switch (key & 7) {
      case 0:
        field.varint = get_varint(pos, end);
        break;
      case 2: {
        uint64_t len = get_varint(pos, end);
        if (len > static_cast<uint64_t>(end - pos))
          throw std::runtime_error("malformed protobuf message");
        field.bytes.assign(pos, pos + len);
        pos += len;
        break;
      }
      default:
        throw std::runtime_error("unsupported protobuf wire type");
    }
    fields.push_back(std::move(field));
  }
  return fields;
}

template <typename Container>
std::vector<Field> parse(const Container &message) {
  return parse(message.data(), message.size());
}

// Bytes of the last occurrence of a field, empty if there is none.
Bytes get_bytes(const std::vector<Field> &fields, uint32_t number) {
  Bytes value;
  for (const Field &field : fields)
    if (field.number == number) value = field.bytes;
  return value;
}

}  // namespace pb

std::string to_hex(const uint8_t *data, size_t len) {
  static const char digits[] = "0123456789abcdef";
  std::string hex;
  for (size_t i = 0; i < len; i++) {
    hex.push_back(digits[data[i] >> 4]);
    hex.push_back(digits[data[i] & 0xf]);
  }
  return hex;
}

template <typename Container>
std::string to_hex(const Container &data) {
  return to_hex(data.data(), data.size());
}

Bytes from_hex(const std::string &hex) {
  if (hex.size() % 2) throw std::runtime_error("invalid hex string");
  Bytes bytes;
  for (size_t i = 0; i < hex.size(); i += 2)
    bytes.push_back(std::stoi(hex.substr(i, 2), nullptr, 16));
  return bytes;
}

rust::Slice<const uint8_t> slice(const Bytes &bytes) {
  return rust::Slice<const uint8_t>(bytes.data(), bytes.size());
}

std::system_error system_error(const char *what) {
  return std::system_error(errno, std::generic_category(), what);
}

// UDP connection to the emulator.
class UdpLink : public trezor_thp::Link {
 public:
  explicit UdpLink(uint16_t port) {
    fd_ = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd_ < 0) throw system_error("socket");
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd_, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0) {
      close(fd_);
      throw system_error("connect");
    }
  }

  ~UdpLink() override { close(fd_); }

  void write_packet(rust::Slice<const uint8_t> packet) override {
    if (send(fd_, packet.data(), packet.size(), 0) < 0)
      throw system_error("send");
  }

  size_t read_packet(rust::Slice<uint8_t> buffer,
                     uint32_t timeout_ms) override {
    pollfd pfd{fd_, POLLIN, 0};
    int ready = poll(&pfd, 1, static_cast<int>(timeout_ms));
    if (ready < 0) throw system_error("poll");
    if (ready == 0) return 0;
    ssize_t len = recv(fd_, buffer.data(), buffer.size(), 0);
    if (len < 0) throw system_error("recv");
    return static_cast<size_t>(len);
  }

 private:
  int fd_;
};

using trezor_thp::Credential;

rust::Vec<uint8_t> to_rust_vec(const Bytes &bytes) {
  rust::Vec<uint8_t> vec;
  vec.reserve(bytes.size());
  for (uint8_t byte : bytes) vec.push_back(byte);
  return vec;
}

// Credentials stored in CREDENTIALS_FILE, one per line: the Trezor's public
// key, the host's private key and the credential, in hex.
std::vector<Credential> load_credentials() {
  std::vector<Credential> credentials;
  std::ifstream file(CREDENTIALS_FILE);
  std::string line;
  while (std::getline(file, line)) {
    std::istringstream fields(line);
    std::string pubkey, privkey, credential;
    if (!(fields >> pubkey >> privkey >> credential)) continue;
    Bytes pubkey_bytes = from_hex(pubkey), privkey_bytes = from_hex(privkey);
    if (pubkey_bytes.size() != 32 || privkey_bytes.size() != 32)
      throw std::runtime_error("invalid key length in credentials file");
    Credential c;
    std::copy(pubkey_bytes.begin(), pubkey_bytes.end(),
              c.trezor_static_pubkey.begin());
    std::copy(privkey_bytes.begin(), privkey_bytes.end(),
              c.host_static_privkey.begin());
    c.credential = to_rust_vec(from_hex(credential));
    credentials.push_back(std::move(c));
  }
  return credentials;
}

void save_credentials(const std::vector<Credential> &credentials) {
  std::string contents;
  for (const Credential &c : credentials)
    contents += to_hex(c.trezor_static_pubkey) + " " +
                to_hex(c.host_static_privkey) + " " + to_hex(c.credential) +
                "\n";
  // The file contains private keys, only the user may read it.
  std::string temp_file = std::string(CREDENTIALS_FILE) + ".tmp";
  unlink(temp_file.c_str());
  int fd = open(temp_file.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
  if (fd < 0) throw system_error("open");
  ssize_t written = write(fd, contents.data(), contents.size());
  close(fd);
  if (written != static_cast<ssize_t>(contents.size()))
    throw system_error("write");
  if (rename(temp_file.c_str(), CREDENTIALS_FILE) < 0)
    throw system_error("rename");
}

class StderrLogger : public trezor_thp::Logger {
 public:
  void log(trezor_thp::LogLevel level, rust::Str target,
           rust::Str message) const noexcept override {
    static const char *const names[] = {"?",    "ERROR", "WARN",
                                        "INFO", "DEBUG", "TRACE"};
    auto index = static_cast<size_t>(level);
    std::cerr << "[" << names[index < 6 ? index : 0] << " " << target << "] "
              << message << std::endl;
  }
};

// Send a message and return the response, confirming button requests.
rust::Vec<uint8_t> call(trezor_thp::Channel &channel, uint16_t message_type,
                        const Bytes &message, uint16_t expected_type) {
  const uint8_t session_id = 0;
  channel.write(session_id, message_type, slice(message));
  while (true) {
    trezor_thp::Message response;
    // Returns false after Config::response_timeout_ms, keep waiting.
    while (!channel.read(response)) {
    }
    if (response.message_type == expected_type) return response.payload;
    if (response.message_type == ButtonRequest) {
      std::cout << "Please confirm on your Trezor." << std::endl;
      channel.write(session_id, ButtonAck, {});
    } else if (response.message_type == Failure) {
      Bytes failure_message = pb::get_bytes(pb::parse(response.payload), 2);
      throw std::runtime_error(
          "Failure: " +
          std::string(failure_message.begin(), failure_message.end()));
    } else {
      throw std::runtime_error("unexpected message type " +
                               std::to_string(response.message_type));
    }
  }
}

void pairing_request(trezor_thp::Channel &channel) {
  Bytes request;
  pb::put_bytes(request, 1, std::string("localhost"));
  pb::put_bytes(request, 2, std::string("trezor-thp-cpp example"));
  call(channel, ThpPairingRequest, request, ThpPairingRequestApproved);
}

void pair_skip(trezor_thp::Channel &channel) {
  pairing_request(channel);
  Bytes select;
  pb::put_varint(select, 1, SKIP_PAIRING);
  call(channel, ThpSelectMethod, select, ThpEndResponse);
  channel.end_pairing();
}

void pair_code_entry(trezor_thp::Channel &channel) {
  pairing_request(channel);
  Bytes select;
  pb::put_varint(select, 1, CODE_ENTRY);
  auto commitment = pb::get_bytes(
      pb::parse(call(channel, ThpSelectMethod, select, ThpCodeEntryCommitment)),
      1);
  auto code_entry = trezor_thp::CodeEntry::create(channel.handshake_hash(),
                                                  slice(commitment));

  Bytes challenge;
  pb::put_bytes(challenge, 1, code_entry->challenge());
  auto cpace_trezor_public_key =
      pb::get_bytes(pb::parse(call(channel, ThpCodeEntryChallenge, challenge,
                                   ThpCodeEntryCpaceTrezor)),
                    1);
  code_entry->set_cpace_trezor_public_key(slice(cpace_trezor_public_key));

  uint32_t code;
  while (true) {
    std::cout << "Enter the code shown on your Trezor:" << std::endl;
    std::string line;
    if (!std::getline(std::cin, line))
      throw std::runtime_error("no code entered");
    if (trezor_thp::parse_code(line, code)) break;
    std::cout << "The code has 6 digits." << std::endl;
  }
  trezor_thp::CpaceHostTag tag = code_entry->cpace_host_tag(code);
  Bytes host_tag;
  pb::put_bytes(host_tag, 1, tag.cpace_host_public_key);
  pb::put_bytes(host_tag, 2, tag.tag);
  auto secret = pb::get_bytes(pb::parse(call(channel, ThpCodeEntryCpaceHostTag,
                                             host_tag, ThpCodeEntrySecret)),
                              1);
  code_entry->verify_secret(slice(secret));
  std::cout << "Paired." << std::endl;
}

// Request a credential for the key used in the handshake and store it.
void request_credential(trezor_thp::Channel &channel,
                        std::vector<Credential> credentials) {
  Bytes request;
  pb::put_bytes(request, 1, channel.host_static_pubkey());
  auto response = pb::parse(
      call(channel, ThpCredentialRequest, request, ThpCredentialResponse));
  Bytes trezor_static_pubkey = pb::get_bytes(response, 1);
  if (trezor_static_pubkey.size() != 32)
    throw std::runtime_error("invalid Trezor static public key");
  Credential credential;
  std::copy(trezor_static_pubkey.begin(), trezor_static_pubkey.end(),
            credential.trezor_static_pubkey.begin());
  credential.host_static_privkey = channel.host_static_privkey();
  credential.credential = to_rust_vec(pb::get_bytes(response, 2));
  credentials.push_back(std::move(credential));
  save_credentials(credentials);
  std::cout << "Credential stored in " << CREDENTIALS_FILE << "." << std::endl;
}

void end_pairing(trezor_thp::Channel &channel) {
  call(channel, ThpEndRequest, {}, ThpEndResponse);
  channel.end_pairing();
}

void ping(trezor_thp::Channel &channel) {
  Bytes ping;
  pb::put_bytes(ping, 1, std::string("trezor-thp-cpp"));
  pb::put_varint(ping, 2, 1);  // button_protection
  Bytes message =
      pb::get_bytes(pb::parse(call(channel, Ping, ping, Success)), 1);
  std::cout << "Success: " << std::string(message.begin(), message.end())
            << std::endl;
}

int run(uint16_t port, bool skip_pairing) {
  std::vector<Credential> credentials = load_credentials();
  std::cout << "Connecting, you may need to unlock your Trezor." << std::endl;
  auto channel = trezor_thp::Channel::open(
      std::make_unique<UdpLink>(port),
      rust::Slice<const Credential>(credentials.data(), credentials.size()),
      trezor_thp::default_config());
  std::cout << "Opened channel " << std::hex << channel->channel_id()
            << std::dec << "." << std::endl;

  // ThpDeviceProperties.pairing_methods
  std::vector<uint64_t> pairing_methods;
  for (const pb::Field &field : pb::parse(channel->device_properties()))
    if (field.number == 5) pairing_methods.push_back(field.varint);
  auto supports = [&](uint64_t method) {
    return std::find(pairing_methods.begin(), pairing_methods.end(), method) !=
           pairing_methods.end();
  };

  if (!channel->needs_pairing()) {
    std::cout << "Already paired." << std::endl;
    end_pairing(*channel);
  } else if (skip_pairing) {
    if (!supports(SKIP_PAIRING))
      throw std::runtime_error("SkipPairing is not supported");
    // Ends the pairing phase.
    pair_skip(*channel);
  } else {
    if (!supports(CODE_ENTRY))
      throw std::runtime_error("CodeEntry is not supported");
    pair_code_entry(*channel);
    request_credential(*channel, credentials);
    end_pairing(*channel);
  }

  ping(*channel);
  return 0;
}

}  // namespace

int main(int argc, char **argv) {
  uint16_t port = 21324;
  bool skip_pairing = false;
  auto log_level = trezor_thp::LogLevel::Info;
  for (int i = 1; i < argc; i++) {
    std::string arg = argv[i];
    if (arg == "--skip-pairing") {
      skip_pairing = true;
    } else if (arg == "--verbose") {
      log_level = trezor_thp::LogLevel::Trace;
    } else {
      port = static_cast<uint16_t>(std::stoi(arg));
    }
  }
  trezor_thp::set_logger(std::make_unique<StderrLogger>(), log_level);
  try {
    return run(port, skip_pairing);
  } catch (const std::exception &e) {
    std::cerr << "Error: " << e.what() << std::endl;
    return 1;
  }
}
