# Culvert (feed relay)

Culvert is in Beta.

## What it is

Some podcast apps, such as Pocket Casts, Overcast and Castro, fetch feeds from their vendor's servers, so they need a public feed address. Without Culvert, a public address means a tunnel, a reverse proxy or a port-forward.

Culvert gives an Audicle server with no inbound access a public feed address from one setting. Audicle opens a connection out to a relay server and keeps it open. A podcast app requests a feed at the relay's address, the relay passes the request down that connection, Audicle answers it, and the relay passes the answer back. No port needs opening on your network.

The official relay is `culvert.minuspod.app`. The relay is a separate open-source project, [Culvert](https://github.com/ttlequals0/Culvert).

Culvert adds a second address next to the one Audicle already has, so existing subscriptions keep their address unless enabling Culvert also turns on feed keys.

With Culvert off, Audicle behaves as before and `remote_feed_url` is empty.

| Situation | Use |
| --- | --- |
| You do not want to open a port or run a reverse proxy | Culvert |
| You have your own domain and a proxy or tunnel you already trust | Your own address, set in `BASE_URL`. Culvert adds nothing |
| Your podcast app runs only on your home network | The local address. No relay needed |

## What it does not do

- It gives no access to the web interface or the REST API. A relayed request can reach only the feed, episode audio, transcripts, chapters, text and artwork, and only with GET and HEAD.
- It serves nothing while your server is off. The relay keeps no copy of a feed or an episode.
- It has no accounts and no sign-up.
- It does not hide traffic from the relay operator (see below).

## What using Culvert exposes

### Short version

A relay operator could learn what you listen to. They cannot get into your Audicle, your accounts or your network. For public podcasts that is a small exposure.

### What a relay can never reach

- The Audicle web interface, the API and your password. Culvert forwards only the feeds, audio, artwork, transcripts, and chapters that podcast apps request.
- Your LLM and other service API keys. They never travel through the relay.
- Anything else on your network.

### What leaves your computer

Culvert is a reverse proxy run by someone else. Your traffic is encrypted between the podcast app and the relay, and again between the relay and Audicle. In between, the relay's code handles it unencrypted.

| What | Who can see it | Kept by the relay | Kept in Cloudflare analytics |
|---|---|---|---|
| Feeds, audio, artwork, transcripts, chapters | Relay operator and Cloudflare, in transit | No | No |
| Your feed key | Relay operator and Cloudflare, in transit | No | Not confirmed, so treat it as kept |
| The listening device's IP address and app name | Relay operator and Cloudflare, in transit | No | A sample, up to 31 days |
| The request path (your address token and a scrambled show ID) | Relay operator and Cloudflare, in transit | No | A sample, up to 31 days |
| Request, byte and connected-time totals for your server | Relay operator | 30 days | No |
| A scrambled form of your server's IP address | Relay operator | Until your server has been away 90 days | No |

The path shows which episodes are fetched and when, which is a record of listening habits. Whoever holds a feed's key can fetch that feed until you regenerate the key. The relay operator can view Cloudflare's sample.

Show names are kept out of remote addresses. Each one is replaced by a hash made with a key that never leaves your server. The feed itself still passes through, so the names are visible in the traffic.

### What your own server receives

Your own server receives the listener's address and app name. It writes the address to its own access log, and to a warning when a feed key is rejected. It does not log or store the app name.

### Other users

Access to your feeds requires their address and a valid feed key.

- Your address contains a random 64-character token.
- Each show's address is scrambled with a key that never leaves your Audicle.
- The feed key is required on every request.
- The relay has no public list or search of servers.

### Where a feed address is more likely to leak

Your podcast app is the more likely place. This is true with any public address, including a tunnel or reverse proxy.

- Some podcast apps send your feed address to their own servers, which fetch the feed for you. That company then holds the full address, key included.
- Some of those services list feeds that users add.
- Sharing an episode from a podcast app can share the audio address, key included.

If a feed address gets out, regenerate that feed's key: in Settings > Publishing > Feeds, open the feed and select **Regenerate key** under Access key. Each feed has its own key, so the other feeds keep their addresses.

### When to choose something else

Run your own relay, or use a tunnel or VPN you control to reach the server, in these cases:

- You relay paid or private podcasts.
- You use local feeds made from your own audio files.
- You do not want anyone outside your home to have a record of what you listen to.

A relay you run yourself removes the operator from the list above. The traffic still passes through Cloudflare.

### Rules for the official relay

Do not share a remote address publicly. It is for your own listening and for people you have deliberately given a feed key.

The relay's own pages are the authority on these points: [privacy and retention](https://github.com/ttlequals0/Culvert/blob/main/docs/privacy.md) and [acceptable use](https://github.com/ttlequals0/Culvert/blob/main/docs/acceptable-use.md). Read both before turning Culvert on.

## Requirements

- **Secret encryption.** Culvert stores its address values encrypted. Set `AUDICLE_MASTER_PASSPHRASE` and restart before turning Culvert on, unless a fresh install already generated a key file. Without a key the Use Culvert switch stays off and Settings says how to fix it. See [Secret encryption](secret-encryption.md).
- **Feed keys.** Every request through Culvert needs a feed key, so Culvert needs feed keys. If keys are off on the default feed when you turn Culvert on, Audicle turns them on for every feed. Local feed URLs then gain a key, which changes them once. Re-add them in your apps. Feed keys cannot be turned off while Culvert is on. See [Feed keys are required](#feed-keys-are-required).
- **A server that stays on.** While your server is off, remote feeds do not load.

## Turn it on

<p align="center">
  <img src="screenshots/settings-culvert-desktop.png" alt="Settings, Culvert section, desktop" width="600">
</p>

1. Open Settings > Services > Culvert.
2. Switch **Use Culvert** on.
3. Read the prompt, **Turn on Culvert?** It says the feed address becomes public through the relay, and that feeds and audio pass through it. The official relay keeps no copy and no record of what you listen to, while another relay's operator decides what it keeps. It also says the server must stay on and, when feed keys are off, that they will be turned on and local feed URLs will change once. It links to the acceptable use policy and the privacy statement.
4. Select **Turn on Culvert**. Audicle creates the address and connects. The worker notices the switch within 5 seconds.
5. Wait for the status to read Connected. The status block displays the state, the last connection time while not connected, and the last error. Settings never displays the relay address or its token.
6. In Settings > Publishing > Feeds, on the Feed page, and on the last setup step, each feed row now has a **Copy URL** menu with **Copy local feed** and **Copy remote feed**, and a QR button.

Give podcast apps the remote feed URL when they live outside your network. Keep using the local feed URL inside it.

The first-run setup page can also turn Culvert on. Its Culvert relay choice shows the same notice and a **Turn on Culvert and continue** button, and nothing is switched on before you select it.

## The remote address

Each feed has a remote feed address next to its local one. It has this shape:

```
https://culvert.minuspod.app/r/<address token>/rss/<hashed show name>.xml?key=<feed key>
```

The address token is the same for every feed on this server and is created on first use. Treat a remote address like a password: the token and the key are both in it.

- **Copy URL and QR.** Each feed row has a single **Copy URL** control and a QR button. While the feed has a remote address, **Copy URL** is a menu: **Copy local feed** copies the local address, and **Copy remote feed** copies the remote one. The QR button opens an **Add to your phone** popup for the remote address. When the relay has an add page, the code opens it. Scan it with the phone's camera, then pick your podcast app on that page. The feed address stays after the `#` in the link, so the relay does not receive it in the page request. A subscription button can pass it to the selected app or service. Otherwise the popup asks whether the phone is an iPhone or iPad or an Android phone, then displays a code for the subscribe link. **Copy link** in the popup copies the plain remote address as a fallback. On Android the link retains the secure `https://` address. Apple Podcasts turns any subscribe link into plain `http://` and would send the feed key in clear text, so on iPhone or iPad the code contains the `https://` address itself. Scan it, copy the address, then in Apple Podcasts open Library, the menu (three dots) and **Follow a Show by URL**, and paste it. The code and link contain the feed key, so treat a screenshot of either like the address. A feed without a remote address displays a popup with the QR code of its local address, and a note about the feed key when the address includes one. Drawing a code sends no network request.
- **Both addresses work.** A request that arrives directly gets the local address in its links. A request that arrives through Culvert gets the remote address in its links, so the audio and artwork follow the address the feed was fetched through.
- **Moving a subscription means re-adding it.** A podcast app subscription is one URL. To move a show between local and remote, add it again in the app.
- **Feed keys.** Remote requests always need the feed's key. A request without a valid key is refused with 401.
- **API.** Feed responses include `remote_feed_url` alongside the local URL. See [API](#api).

## Turn it off

Switch **Use Culvert** off. Audicle closes the connection and keeps the address.

- Remote URLs stop working while Culvert is off. They work again, unchanged, when you turn it back on.
- Local feeds are not affected.
- The relay forgets an address that has not connected for its idle period. The idle period comes from the relay. After that the old remote URLs cannot be used again. Turn Culvert on before then to keep them.
- Feed keys stay on.
- When Culvert is off and an address exists, Settings displays the date until which the relay retains the address, and the time remaining. If the date is unknown or has passed, the notice indicates this and suggests turning Culvert on to verify the address.

## Reset the address and rotate the secret

The **Address** block in Settings > Services > Culvert appears once an address exists.

- **Reset address** creates a new address. It opens **Reset the Culvert address?** and changes only after **Reset address** is selected in that prompt. Every remote feed URL changes, and podcast apps that use a remote URL stop updating until the feeds are re-added. Local feed URLs do not change. The request is `POST /api/v1/culvert/reset?confirm=true`.
- **Rotate secret** replaces the secret this server uses to prove it owns the address. It is available when Culvert is enabled and connected, and the label reads **Rotating secret...** until the relay responds. Remote URLs remain the same. The result appears below the buttons: rotated with the time, not connected, failed with a reason, or unknown. Unknown means the relay may already hold the new secret, and the next connection settles it. The request is `POST /api/v1/culvert/rotate`.

## Run your own relay

The relay is open source. To use your own, put its address in the **Relay server** field. Changing server creates a new address, as below. **Reset to default** returns to the official relay. It is disabled when the official relay is in use. If an address exists, **Reset to default** prompts for confirmation first. See the [Culvert repository](https://github.com/ttlequals0/Culvert) for how to deploy one. Whoever runs a relay sets its own limits and rules, and its own privacy practices.

## Known limitations

- The relay operator and Cloudflare can see relayed traffic in transit.
- The official relay runs with daily limits that every user shares, so heavy use by others can slow it or stop it for a time. Limits are best effort.
- Your server must be online. Nothing is served while it is off.
- Resetting the address, or changing the relay server, breaks every remote subscription.
- A subscription moved between local and remote must be re-added in the podcast app.

## Feed keys are required

Turning Culvert on turns feed keys on for every feed, because the remote address is public.

- Each feed's "Require a key" switch is shown on and cannot be turned off while Culvert is on.
- A feed that had its own override set to off is returned to the default, which is on.
- A request to turn a key off while Culvert is on is refused with 409 and a message.
- Turning Culvert off leaves keys on. Turning them off afterwards is a separate step.
- Requests that arrive through the relay never get the logged-in admin exemption. They always need the key.

Local URLs gain a key too, so a subscription made before you turned Culvert on needs the new URL.

## Change the relay server

Settings > Services > Culvert > Relay server takes an HTTPS URL with a host and no path, such as `https://relay.example.com`. Use the final address. Audicle rejects redirects to keep the relay credentials on the server you chose.

A different relay needs a new address. If an address exists, Audicle opens **Change the relay server?** before switching, or **Reset the relay server to the default?** for the default relay. Every remote feed URL changes. Add the new URLs to your podcast apps to keep receiving updates. The old server forgets the old address on its own. Audicle switches servers only after you confirm. `PUT /api/v1/culvert` with a new `server_url` returns 409 unless `confirm` is `true`.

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
| Address lost | The relay no longer has this address | Audicle does not create a new one. Reset the address, then re-add the feeds in the podcast apps |
| Secret rejected | The relay refused the secret | Often a backup from before a reset or a rotation was restored. Reset the address, which changes every remote URL |
| In use by another instance | Another Audicle holds this address | Turn Culvert off on the other one, or reset the address here |
| Relay version not supported | Audicle and the relay disagree on version | Update Audicle. It checks again every hour |
| No status yet | The background worker has not reported | Wait a minute and reload. If it stays, read the server log |

The last error is displayed under the status as a short phrase, for example "the relay answered with status 502".

The same state appears as the **Culvert** row under **System health** in the System status section at the top of Settings. The row is hidden when Culvert is disabled. See [Deployment](DEPLOYMENT.md#system-status).

If a remote URL returns 401, the key is missing or wrong. Copy the URL again from Feeds.

## API

| Route | Use |
| --- | --- |
| `GET /api/v1/culvert` | State, status, `rotation`, `identity_exists`, `crypto_ready`, `feed_auth_enabled`, `server_url`, and `default_server_url`. The response includes no address, route token, secret, or slug key |
| `PUT /api/v1/culvert` | Set `enabled`, `server_url` and `confirm`. The response adds `feed_auth_turned_on`, true when the change enabled feed keys |
| `POST /api/v1/culvert/rotate` | Replace the secret; remote URLs stay the same |
| `POST /api/v1/culvert/reset?confirm=true` | Create a new address; every remote URL changes |

`CULVERT_ENABLED` and `CULVERT_SERVER_URL` are saved through these routes, not the generic settings form. See [Environment variables](environment-variables.md).

[< Documentation](README.md)
