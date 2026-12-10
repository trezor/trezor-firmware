# Participants and channels

| Participant | Responsibility |
| --- | --- |
| Wallet application | Requests an action on the unlocked wallet's connection. |
| Trezor | Holds wallet keys and the adopted head, verifies proofs and authorizes changes. |
| Local service (wardd) | Stores WARD records in a local Evolu database, serves proofs and coordinates publication and recovery. |
| Evolu replication service | Relays encrypted changes between hosts. Each host rebuilds its own tree. |
| WARD Manager | Keeps the current head and predecessor per wallet, orders changes and attests that head. The MVP runs without it. |

## Wallet channel

The wallet application relays exchanges between the Trezor and wardd on one device session.
On the paired Trezor Host Protocol, the user grants one host the WARD application role. Replacing
its pinned key requires a held confirmation. On older transports the device cannot identify the
host: each operation's own confirmation is the only control, and any connected application can make
the device display a stored entry (the value stays on the device's screen).

The local service listens on a unix domain socket that only the user's own processes can reach (a
named pipe on Windows); no web page can connect. It also requires a client pairing token. The
token never crosses the socket: the service proves it first, then the client does, so a process
holding the socket path while the service is down learns nothing.
A separate WARD credential grants access to the replicated wallet store. 

## Dedicated service channel

Removed. In this configuration the application requested an action and the Trezor contacted wardd
directly on a separate interface ([F11](implementation/f11-service-channel.md)). It was built and
dropped: the wallet channel's application role covers its use.
