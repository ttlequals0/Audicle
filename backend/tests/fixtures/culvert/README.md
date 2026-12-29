# Fixtures

Each scenario has one JSON transcript, written by hand from `protocol.md`. `index.json` lists them. MinusPod's fake relay and Culvert's tests replay the same files.

## index.json

```json
{"contract": "0.3.0", "fixtures": [{"name": "get_feed", "file": "get_feed.json", "description": "..."}]}
```

## Transcript

```json
{
  "name": "get_feed",
  "contract": "0.3.0",
  "description": "One line.",
  "steps": [ ... ]
}
```

`steps` are in wire order. Every step has an `actor` (`app`, `relay`, or `listener`) and a `kind`. All header names are lowercase.

| Kind | Actor | Keys | Meaning |
|---|---|---|---|
| `connect` | app | `headers`, `conn`? | The upgrade request with the connect headers. |
| `upgrade` | relay | `status`, `headers`, `conn`? | The upgrade response. A non-101 status ends the attempt. |
| `text` | app or relay | `frame`, `conn`? | A text frame, an object with a `type`. |
| `binary` | app | `id`, `payload_b64`, `conn`? | A binary frame. `payload_b64` is only the payload, without the 4-byte ID stored in `id`. |
| `http_request` | listener | `method`, `path`, `query`, `headers`, `ip`, `stream`? | A request to `/r/<token>/...`. `path` is the full path, `query` has no `?`. |
| `http_response` | relay | `status`, `headers`, `body_b64`, `stream`? | The response that the listener receives. |
| `close` | app or relay | `code`, `conn`? | A WebSocket close. |
| `listener_disconnect` | listener | `stream` | The listener disconnects before the response ends. |
| `ping` | app | `conn`? | The text frame `ping`, which is not JSON. |
| `pong` | relay | `conn`? | The text frame `pong`, which the runtime sends without waking the object. |
| `wait` | any | `seconds` | Time passes without a frame. |

- `conn` is a string that names the socket. It defaults to one socket if absent. Use it if a transcript has more than one connection.
- `stream` is the relay-assigned ID of the stream for a listener request. It is set on `http_request`, `http_response`, and `listener_disconnect` whenever a `req` frame exists for the request, and is absent for requests that the Worker answers alone.
- For a relayed request, `req.path`, `req.query`, and `req.clientIp` follow from the `http_request`. `req.headers` is its headers filtered to the forwarded allowlist. `http_response.headers` equals the headers of the `res` frame. `http_response.body_b64` is the concatenation of that stream's binary payloads. A relay-generated failure (502, 504) has an empty body and one `X-Culvert` header. The security headers that the relay adds to every listener response (see protocol.md) are not listed in transcripts.
- `body_b64` is empty for a response without a body.
- Tokens, secrets, and keys are generated placeholders. The token never appears in `req.path`.
