package com.satoshilabs.trezor.ward.relay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Duration;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * The Java binding of the <b>wardd relay</b> -- for Lark and any other JVM host that talks to a
 * Trezor.
 *
 * <p>{@code wardd} is the local WARD service: it holds the wallet's replica (in Evolu), the WM
 * client and the order of every sync, catch-up and flush. A binding carries messages between it
 * and the device on the session the host already holds, and nothing more -- the same contract the
 * Connect, Python and Rust bindings implement ({@code packages/ward-core/relay.md} in
 * trezor-suite, version 3.x):
 *
 * <pre>
 * client -&gt; wardd   {id, method, params}
 * wardd  -&gt; client  {id, deviceCall: {name, message}}    send this to the device
 * client -&gt; wardd   {id, deviceReply: {name, message}}   what the device said, pulls included
 * wardd  -&gt; client  {id, result} | {id, error: {code, message}}
 * </pre>
 *
 * <p>Calls are sequential and blocking, as a device session's calls are. One instance is one
 * socket; not for concurrent use.
 */
public final class WarddClient implements AutoCloseable {
    public static final URI DEFAULT_URL = URI.create("ws://127.0.0.1:21329");
    public static final String RELAY_PROTOCOL_VERSION = "3.0";

    // The handshake's proofs: HMAC-SHA256(utf8(token), tag || client nonce || wardd nonce). wardd
    // proves the token in `hello`, the client in `auth`; the token itself never crosses the socket.
    private static final byte[] PROOF_WARDD = "WARD RELAY v3 wardd".getBytes(StandardCharsets.UTF_8);
    private static final byte[] PROOF_CLIENT = "WARD RELAY v3 client".getBytes(StandardCharsets.UTF_8);
    private static final Set<String> LOOPBACK = Set.of("127.0.0.1", "localhost", "[::1]", "::1");

    /**
     * The only messages wardd may put on the device: its sync and flush conversation. Anything
     * else is answered as a {@code Failure} without reaching the device.
     */
    public static final Set<String> DEVICE_CALLS = Set.of(
            "WardSync", "WardIngestAttestation", "WardReconcile", "WardVerifyChain",
            "WardRejoin", "WardFlushQueue", "WardEntryAck", "WardChainLinkAck");

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HexFormat HEX = HexFormat.of();
    private static final Object CLOSED = new Object();

    private final WebSocket socket;
    private final BlockingQueue<Object> inbox;
    private final Duration timeout;
    private long nextId = 1;

    private WarddClient(WebSocket socket, BlockingQueue<Object> inbox, Duration timeout) {
        this.socket = socket;
        this.inbox = inbox;
        this.timeout = timeout;
    }

    public static WarddClient connect(URI url, String token) throws WarddException {
        return connect(url, token, Duration.ofMinutes(5));
    }

    /**
     * Open the socket and run the handshake: wardd proves the pairing token first, and nothing else
     * is sent to a wardd that cannot. {@code timeout} bounds every wait for wardd -- generous by
     * default, since a conversation waits on the user confirming on the device.
     *
     * <p>NO Origin header is sent: only a browser sends one, and wardd checks it against its
     * allow-list; a local process is admitted on the token alone.
     */
    public static WarddClient connect(URI url, String token, Duration timeout) throws WarddException {
        if (!"ws".equals(url.getScheme()) || url.getHost() == null || !LOOPBACK.contains(url.getHost())) {
            throw new IllegalArgumentException("wardd is reached over ws:// on loopback, not " + url);
        }
        BlockingQueue<Object> inbox = new LinkedBlockingQueue<>();
        WebSocket socket;
        try {
            socket = HttpClient.newHttpClient()
                    .newWebSocketBuilder()
                    .connectTimeout(Duration.ofSeconds(10))
                    .buildAsync(url, new Inbox(inbox))
                    .get(15, TimeUnit.SECONDS);
        } catch (ExecutionException | TimeoutException e) {
            throw new WarddException("unreachable", "wardd is not reachable at " + url, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new WarddException("unreachable", "interrupted", e);
        }
        WarddClient client = new WarddClient(socket, inbox, timeout);
        try {
            client.handshake(token);
        } catch (WarddException | RuntimeException e) {
            client.close();
            throw e;
        }
        return client;
    }

    private void handshake(String token) throws WarddException {
        byte[] clientNonce = new byte[32];
        new java.security.SecureRandom().nextBytes(clientNonce);
        ObjectNode hello = JSON.createObjectNode()
                .put("version", RELAY_PROTOCOL_VERSION)
                .put("nonce", HEX.formatHex(clientNonce));
        JsonNode result = call("hello", hello, null);
        byte[] warddNonce = hex32(result.path("nonce"));
        byte[] proof = hex32(result.path("proof"));
        if (warddNonce == null
                || proof == null
                || !java.security.MessageDigest.isEqual(proof, relayProof(token, PROOF_WARDD, clientNonce, warddNonce))) {
            throw new WarddException("unauthorised", "wardd did not prove the pairing token");
        }
        ObjectNode auth = JSON.createObjectNode()
                .put("proof", HEX.formatHex(relayProof(token, PROOF_CLIENT, clientNonce, warddNonce)));
        call("auth", auth, null);
    }

    private static byte[] hex32(JsonNode node) {
        if (!node.isTextual()) {
            return null;
        }
        try {
            byte[] b = HEX.parseHex(node.asText());
            return b.length == 32 ? b : null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    static byte[] relayProof(String token, byte[] tag, byte[] clientNonce, byte[] warddNonce) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(token.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            mac.update(tag);
            mac.update(clientNonce);
            mac.update(warddNonce);
            return mac.doFinal();
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("HmacSHA256 is a required JDK algorithm", e);
        }
    }

    /**
     * One call; a CONVERSATION when wardd needs the device, answered through {@code pipe}.
     *
     * <p>EVERY deviceCall GETS A deviceReply: a {@link PipeException} -- or a pipe that throws
     * anything at all -- goes back as a {@code Failure}, so wardd ends the conversation and
     * releases the wallet instead of waiting.
     */
    public JsonNode call(String method, ObjectNode params, WardPipe pipe) throws WarddException {
        long id = nextId++;
        ObjectNode frame = JSON.createObjectNode().put("id", id).put("method", method);
        frame.set("params", params == null ? JSON.createObjectNode() : params);
        send(frame);
        while (true) {
            JsonNode in = receive();
            if (in.path("id").asLong(-1) != id) {
                continue;
            }
            if (in.has("deviceCall")) {
                JsonNode call = in.get("deviceCall");
                DeviceMessage request = new DeviceMessage(
                        call.path("name").asText(),
                        call.path("message").isObject()
                                ? (ObjectNode) call.get("message")
                                : JSON.createObjectNode());
                ObjectNode reply = JSON.createObjectNode().put("id", id);
                reply.set("deviceReply", answer(method, pipe, request));
                send(reply);
                continue;
            }
            if (in.has("error")) {
                JsonNode error = in.get("error");
                throw new WarddException(error.path("code").asText("internal"), error.path("message").asText());
            }
            if (!in.has("result")) {
                throw new WarddException("protocol", "a frame with neither result nor error");
            }
            return in.get("result");
        }
    }

    /**
     * Select the wallet: by {@code wardId}, or, when null, the device's own, which wardd asks the
     * device for ({@code WardSync}) through {@code pipe}, as it does every other device request.
     * The client derives the replica's WARD child from the 64-byte {@code evoluNode}. A wardd
     * started with {@code --memory} needs none.
     */
    public JsonNode openStore(WardPipe pipe, byte[] wardId, byte[] evoluNode) throws WarddException {
        ObjectNode params = JSON.createObjectNode();
        if (wardId != null) {
            params.put("wardId", HEX.formatHex(wardId));
        }
        if (evoluNode != null) {
            if (evoluNode.length != 64) {
                throw new WarddException("protocol", "evoluNode must be a 64-byte SLIP-21 node");
            }
            try {
                Mac mac = Mac.getInstance("HmacSHA512");
                mac.init(new SecretKeySpec(evoluNode, 0, 32, "HmacSHA512"));
                mac.update((byte) 0);
                byte[] child = mac.doFinal("WARD".getBytes(StandardCharsets.US_ASCII));
                params.put("wardOwnerSecret", HEX.formatHex(child, 32, 64));
                Arrays.fill(child, (byte) 0);
            } catch (GeneralSecurityException e) {
                throw new WarddException("protocol", "could not derive the WARD owner", e);
            }
        }
        return call("openStore", params, wardId == null ? pipe : null);
    }

    /**
     * Bring the device to the WM's head. {@code rejoin} recovers a device on a fork, discarding its
     * changes above it -- confirmed on the device; without it wardd answers {@code needs_rejoin}.
     */
    public JsonNode sync(WardPipe pipe, boolean rejoin) throws WarddException {
        return call("sync", JSON.createObjectNode().put("rejoin", rejoin), pipe);
    }

    /** Publish everything queued, syncing after each transition; batched up to {@code maxBatch}. */
    public JsonNode flush(WardPipe pipe, int maxBatch) throws WarddException {
        return call("flush", JSON.createObjectNode().put("maxBatch", maxBatch), pipe);
    }

    /** The replica's head and the WM's, for the store last opened. */
    public JsonNode status() throws WarddException {
        return call("status", null, null);
    }

    /**
     * Answer one pull from wardd's replica, for a host driving a pulling call itself. {@code staged}
     * is CUMULATIVE for a batched flush: every (entry_key, commit) folded so far.
     */
    public JsonNode serveEntry(ObjectNode request, List<byte[][]> staged) throws WarddException {
        ObjectNode params = JSON.createObjectNode();
        params.set("request", request);
        ArrayNode list = params.putArray("staged");
        for (byte[][] pair : staged) {
            list.addArray().add(HEX.formatHex(pair[0])).add(HEX.formatHex(pair[1]));
        }
        return call("serveEntry", params, null);
    }

    /** Store and publish what a write handed back (a WardLeafAck / WardFlushQueueAck body). */
    public JsonNode applyResult(ObjectNode result) throws WarddException {
        return call("applyResult", result, null);
    }

    @Override
    public void close() {
        try {
            socket.sendClose(WebSocket.NORMAL_CLOSURE, "").get(5, TimeUnit.SECONDS);
        } catch (Exception ignored) {
            // closing anyway
        }
        socket.abort();
    }

    private static ObjectNode answer(String method, WardPipe pipe, DeviceMessage request) {
        ObjectNode reply = JSON.createObjectNode();
        try {
            if (!DEVICE_CALLS.contains(request.name())
                    && !(method.equals("revert") && request.name().equals("WardRollback"))) {
                throw PipeException.broken("wardd may not send " + request.name());
            }
            if (pipe == null) {
                throw PipeException.broken("no device to answer " + request.name());
            }
            DeviceMessage response = pipe.call(request);
            reply.put("name", response.name());
            reply.set("message", response.message());
        } catch (PipeException e) {
            ObjectNode body = reply.put("name", "Failure").putObject("message");
            if (e.code() != null) {
                body.put("code", e.code());
            }
            body.put("message", String.valueOf(e.getMessage()));
        } catch (RuntimeException e) {
            reply.put("name", "Failure").putObject("message").put("message", String.valueOf(e));
        }
        return reply;
    }

    private void send(ObjectNode frame) throws WarddException {
        try {
            socket.sendText(JSON.writeValueAsString(frame), true).get(30, TimeUnit.SECONDS);
        } catch (Exception e) {
            throw new WarddException("closed", "could not send to wardd", e);
        }
    }

    private JsonNode receive() throws WarddException {
        Object item;
        try {
            item = inbox.poll(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new WarddException("closed", "interrupted", e);
        }
        if (item == null) {
            throw new WarddException("timeout", "no answer from wardd within " + timeout);
        }
        if (item == CLOSED || item instanceof Throwable) {
            inbox.add(item); // stays closed for any later call
            if (item instanceof WarddException e) {
                throw e;
            }
            throw new WarddException("closed", "wardd closed the connection");
        }
        try {
            return JSON.readTree((String) item);
        } catch (Exception e) {
            throw new WarddException("protocol", "wardd sent a frame that is not JSON", e);
        }
    }

    /** Collects whole text messages; pings are answered with pongs by the JDK itself. */
    private static final int MAX_MESSAGE = 16 << 20;

    private static final class Inbox implements WebSocket.Listener {
        private final BlockingQueue<Object> inbox;
        private final StringBuilder partial = new StringBuilder();

        Inbox(BlockingQueue<Object> inbox) {
            this.inbox = inbox;
        }

        @Override
        public CompletionStage<?> onText(WebSocket ws, CharSequence data, boolean last) {
            if (partial.length() + data.length() > MAX_MESSAGE) {
                // a bound on what wardd can make this client buffer; the socket is done
                inbox.add(new WarddException("protocol", "wardd sent an oversized message"));
                ws.abort();
                return null;
            }
            partial.append(data);
            if (last) {
                inbox.add(partial.toString());
                partial.setLength(0);
            }
            ws.request(1);
            return null;
        }

        @Override
        public CompletionStage<?> onClose(WebSocket ws, int status, String reason) {
            inbox.add(CLOSED);
            return null;
        }

        @Override
        public void onError(WebSocket ws, Throwable error) {
            inbox.add(error);
        }
    }
}
