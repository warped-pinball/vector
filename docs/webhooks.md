# Webhooks

A webhook lets a service off your local network hear about a few board events: the board starting up, a fault being raised or cleared, a game being played, a change to the machine's adjustments or the board's settings, the switch health after a game, a software update, and a daily heartbeat. The board POSTs each event to one URL you choose.

Webhooks are **off unless you turn them on**. With no webhook registered the board opens no outbound connections for them.

## Registering a webhook

On the board's **Admin** page, go to **Settings > Webhook**. Enter the URL and secret, then select **Save Webhook**. **Check Status** shows where events go and the result of the last attempt. **Turn Off Webhook** stops sending and forgets the URL and secret.

To set it up from a script instead, call the authenticated [`/api/webhook/target`](routes.md) route (see [Authentication](authentication.md) for signing the request):

```json
{"url": "https://example.com/hooks/vector", "secret": "a-long-random-string"}
```

- `url` must start with `https://` or `http://`, with at most 128 characters after that. See [HTTPS or HTTP](#https-or-http).
- `secret` is 1-32 ASCII characters. The board never sends it; it only signs with it.

The registration is saved in the board's FRAM, so it survives reboots and software updates. To stop sending and forget the registration, send `{"enable": false}`. A factory reset also removes it.

[`/api/webhook/status`](routes.md) (authenticated) shows the registered URL, how many events are waiting, and the result of the last attempt. That's useful while you are setting up a receiver:

```json
{"url": "https://example.com/hooks/vector", "queued": 0, "last_status": 200, "last_error": null, "https": true}
```

## What the board sends

```
POST /hooks/vector HTTP/1.1
Content-Type: application/json
X-Vector-Signature: 3f1c...e9   (64 hex characters)

{"machine_id": "a1b2c3d4", "type": "end_of_game", "boot": "9f3a61c2", "n": 7, "data": {"game_num": 42, "players": 2}}
```

| Field | Meaning |
| --- | --- |
| `machine_id` | The same id as [`/api/machine_id`](routes.md) and Origin messages |
| `type` | One of the events below |
| `boot` | A random id the board picks every time it powers up |
| `n` | Counts up from 1 after every boot. Within one `boot`, a gap means an event was lost and a repeat can be dropped |
| `data` | Event details, when the event has any |

| `type` | `data` | Sent when |
| --- | --- | --- |
| `reset` | `version`: firmware version; `system`: e.g. `"wpc"`; `game`: the game's name | The board has started up (usually `n: 1`; a fault raised during boot can come first) |
| `fault` | `fault`: the fault text, e.g. `"HDWR02: No Bus Activity"` | A fault is raised |
| `fault_cleared` | `fault`: the fault code, e.g. `"WIFI02"` | A raised fault clears |
| `end_of_game` | `game_num`; `players`: how many players played | A game ends |
| `switch_health` | `switches`: `[row, column, health, label]` for every switch the game defines; `health` is 0-100, as on the board's switch diagnostics page | About 30 seconds after a game ends |
| `adjustments_changed` | `profile`: the name of the saved adjustment profile that now matches, or `null` | The machine's adjustments changed, in the machine's own menu or by restoring a profile. The board looks every five minutes |

| `settings_changed` | `setting` and its new `value`. Settings: `tournament_mode`, `score_format` (the format id), `show_ip_address`, `claim_scores`, `enter_initials_on_game`, `midnight_madness_enabled`, `midnight_madness_always` | A setting is changed from the board's web pages or API |
| `update_available` | `version`: the running firmware; `available`: the newer one | An update check finds a newer version. The board only checks when someone opens its Admin page, and reports each version once per boot |
| `update_installed` | `version`: the running firmware; `previous`: the one it replaced | The board has restarted after a software update |
| `heartbeat` | `uptime_days`; `free_memory` in bytes; `wifi_rssi` in dBm; `games`: games played since boot; `faults`: codes of the faults raised now | Every 24 hours of uptime. If a day passes with no heartbeat, the board is off, off WiFi, or cannot reach you |

A change to the WiFi network or the board password is not reported: those are set in setup mode, which ends in a restart, and the board keeps no record of the old values to compare against. EM boards have no adjustments or switch matrix to report, so they send neither of the last two events.

## Verifying a request

`X-Vector-Signature` is the hex HMAC-SHA256 of the raw request body, keyed with your secret. Check it before trusting anything in the body:

```python
import hashlib
import hmac


def is_from_my_board(raw_body: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

To refuse a replayed request, remember the highest `n` you have seen for each `boot` and drop anything at or below it.

## HTTPS or HTTP

Use `http://` whenever your receiver accepts it: it is far lighter on the board, and every request is signed either way. Most hosted services (Discord, Slack, Zapier and the like) only accept `https://`, so `http://` usually means a receiver you run yourself.

An `https://` connection is encrypted, but the board has no certificate store to check your server's certificate against. The signature is what proves a request came from your board. A device that controls the network path can act as your server: it can read events or stop them. It cannot make or change an event without the secret, and the board never sends the secret.

An `http://` connection is not encrypted, so anyone on the network path can read the events. They are still signed. In return the board skips the TLS handshake, which is the costly part of a send: it takes about 30 KB of the board's memory and holds its processor for one to six seconds.

Either way the board reads only the status code of the reply, so a false server cannot control the board.

### Boards built on the original Pico W

A System 11 board built on the original Pico W does not have the memory for `https://`. Messages to an `https://` address will almost always fail, so use an `http://` address on these boards. The admin page says so when you enter an `https://` address there, and `/api/webhook/status` reports `"https": false`. Boards built on the Pico 2 W are not affected.

If the service you want only takes `https://`, put something in between that takes `http://` from the board and passes the message on:

- **A device on your own network.** Home Assistant, Node-RED, n8n or a short script on a Raspberry Pi or an always-on computer can receive the board's `http://` request and send it on to Discord, Slack or any other `https://` address. This is also the place to check the signature and to reshape the message, since most chat services expect their own format. Home Assistant takes webhooks at `http://<its address>:8123/api/webhook/<id>`.
- **A relay service on the internet.** Some services give you an address that takes plain `http://` and forwards each request to an `https://` address you choose. When we checked in December 2026, Hookdeck's addresses (`hkdk.events`) answered plain `http://` requests. Try yours with `http://` before you rely on it, because many services redirect `http://` to `https://`, and the board does not follow redirects to `https://` any better than it sends to it.
- **A service that takes `http://` itself.** When we checked, IFTTT's Webhooks service (`maker.ifttt.com`) and the phone notification services ntfy (`ntfy.sh`) and Pushover answered plain `http://` requests. Zapier, Make, Pipedream, Discord and Slack redirected to `https://`.

Between the board and the relay the message is not encrypted, so anyone on that path can read it. It is still signed.

## Delivery

Delivery is best effort. Events wait in a short queue on the board (6 events; the oldest is dropped when it is full) and are sent one at a time in the background, starting about ten seconds after the first is raised. If a request fails or returns anything other than a 2xx status, the board retries it once about 30 seconds later and then drops it. While the board is off WiFi, events wait in that same queue. A software update drops the events that are waiting.

If the board is short of free memory it does not start a send; that counts as a failed attempt.

Reply quickly with any 2xx status; the board reads the status code and nothing else.
