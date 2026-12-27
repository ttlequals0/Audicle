# Culvert

Culvert gives each feed a public address that podcast apps can reach from anywhere. Audicle opens one outbound connection to a relay server, and the relay passes requests for your feeds and audio back through it. This server needs no open port, no domain and no tunnel.

## When to use it

| Situation | Use |
| --- | --- |
| You do not want to open a port or run a reverse proxy | Culvert |
| You have your own domain and a proxy or tunnel you already trust | Your own address, set in `BASE_URL`. Culvert adds nothing |
| Your podcast app runs only on your home network | The local address. No relay needed |

With Culvert off, Audicle behaves as before and `remote_feed_url` is empty.

## Turn it on

<p align="center">
  <img src="screenshots/settings-culvert-desktop.png" alt="Settings, Culvert section, desktop" width="600">
</p>

1. Open Settings > Services > Culvert. The first-run setup page can also turn it on, through the Culvert relay choice in its feed access step.
2. Read the notice, then choose Turn on Culvert.
3. Wait for the status to read Connected. The worker notices the switch within 5 seconds. The public address appears below the status.
4. In Settings > Publishing > Feeds, or on the Feed page, each feed now has a Local and a Remote URL, each with Copy and QR.

Give podcast apps the Remote URL when they live outside your network. Keep using the Local URL inside it.

To turn it off, use the same switch. Your address is kept, so turning it back on restores the same remote URLs.

## What the relay operator can see

Your feeds and audio pass through the relay to reach the podcast app. The relay operator can see:

- which feed and media addresses are requested, and when
- the network address and app name of each listener
- the size of what is sent

The default relay does not keep a copy of feeds or audio. A relay run by someone else is governed by that operator's own policy, so read it before you change the server.

The relay cannot see your admin password, your Settings or your other data. It forwards only the feed and media routes. The web interface and `/api` are never reachable through it.

## Feed keys are required

Turning Culvert on turns feed keys on for every feed, because the remote address is public.

- Each feed's "Require a key" switch is shown on and cannot be turned off while Culvert is on.
- A feed that had its own override set to off is returned to the default, which is on.
- A request to turn a key off while Culvert is on is refused with 409 and a message.
- Turning Culvert off leaves keys on. Turning them off afterwards is a separate step.
- Requests that arrive through the relay never get the logged-in admin exemption. They always need the key.

Local URLs gain a key too, so a subscription made before you turned Culvert on needs the new URL.

## Change the relay server

Settings > Services > Culvert > Relay server takes an HTTPS URL with a host and no path, such as `https://relay.example.com`.

A different relay needs a new address. If you already have an address, Audicle shows a warning first: every remote URL changes and listeners must subscribe again. It changes the server only after you confirm. The API behaves the same way: `PUT /api/v1/culvert` with a new `server_url` returns 409 unless `confirm` is `true`.

## Limits

| Limit | Value |
| --- | --- |
| Request methods | GET and HEAD |
| Request header size | 8192 characters per header |
| Response chunk size | up to 1 MiB, 256 KiB by default |
| Streams at once | up to 16 |
| Window per stream | up to 8 MiB |

The relay also sets its own limits per instance, such as a daily request count and traffic volume. When it applies them, the status reads Limited and Audicle retries by itself.

## Backups

The address and secret are stored in the database. Restoring an old backup restores the old address. If the relay no longer knows it, the status shows Secret rejected or Address lost.

## Troubleshooting

| Status | Meaning | What to do |
| --- | --- | --- |
| Connecting | Opening the connection | Wait a few seconds |
| Connected | Working | Nothing |
| Reconnecting | The connection dropped | Wait. Act only if it lasts |
| Offline | The relay cannot be reached | Check this server's internet access and the relay server setting |
| Limited | The relay is limiting this instance | Wait. Audicle retries |
| Address lost | The relay no longer has this address | Audicle does not create a new one for you |
| Secret rejected | The relay refused the secret | Often a restored backup. Remote URLs have to be replaced |
| In use by another instance | Another Audicle holds this address | Turn Culvert off on the other one |
| Relay version not supported | Audicle and the relay disagree on version | Update Audicle. It checks again every hour |
| No status yet | The background worker has not reported | Wait a minute and reload. If it stays, read the server log |

The last error is shown under the status as a short phrase, for example "the relay answered with status 502".

If a remote URL returns 401, the key is missing or wrong. Copy the URL again from Feeds.

## API

| Route | Use |
| --- | --- |
| `GET /api/v1/culvert` | State, status and the public address |
| `PUT /api/v1/culvert` | Set `enabled`, `server_url` and `confirm` |
| `POST /api/v1/culvert/rotate` | Replace the secret; remote URLs stay the same |
| `POST /api/v1/culvert/reset?confirm=true` | Create a new address; every remote URL changes |

`CULVERT_ENABLED` and `CULVERT_SERVER_URL` are saved through these routes, not the generic settings form. See [Environment variables](environment-variables.md).

[< Documentation](README.md)
