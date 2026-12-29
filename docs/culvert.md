# Culvert (feed relay)

Culvert is in Beta.

## What it is

Some podcast apps, such as Pocket Casts, Overcast, and Castro, fetch feeds from their vendor's servers, so they require a public feed address. Without Culvert, a public address means a tunnel, a reverse proxy, or a port forward.

Culvert gives an Audicle server with no inbound access a public feed address from one setting. Audicle opens a connection out to a relay server and keeps it open. A podcast app requests a feed at the relay's address. The relay passes the request down that connection, Audicle responds to it, and the relay returns the response. No port requires opening on your network.

The official relay is `culvert.minuspod.app`. The relay is a separate open-source project, [Culvert](https://github.com/ttlequals0/Culvert).

Culvert adds a second address alongside the one Audicle already has, so existing subscriptions retain their address unless enabling Culvert also enables feed keys.

When Culvert is disabled, Audicle behaves as before, and `remote_feed_url` is empty.

| Situation | Use |
| --- | --- |
| You do not want to open a port or run a reverse proxy | Culvert |
| You have your own domain and a proxy or tunnel you already trust | Your own address, set in `BASE_URL`. Culvert adds nothing |
| Your podcast app runs only on your home network | The local address. No relay is needed |

## What it does not do

- It gives no access to the web interface or the REST API. A relayed request can reach only the feed, episode audio, transcripts, chapters, text, and artwork, and only with GET and HEAD.
- It serves nothing while your server is off. The relay retains no copy of a feed or an episode.
- It has no accounts and no sign-up.
- It does not hide traffic from the relay operator (see below).

## What using Culvert exposes

### Short version

A relay operator could learn what you listen to. They cannot access your Audicle, your accounts, or your network. For public podcasts that is a small exposure.

### What a relay can never reach

- The Audicle web interface, the API, and your password. Culvert forwards only the feeds, audio, artwork, transcripts, and chapters that podcast apps request.
- Your LLM and other service API keys. They never travel through the relay.
- Anything else on your network.

### What leaves your computer

Culvert is a reverse proxy run by someone else. Your traffic is encrypted between the podcast app and the relay, and between the relay and Audicle. In between, the relay's code handles it unencrypted.

| What | Who can see it | Kept by the relay | Kept in Cloudflare analytics |
|---|---|---|---|
| Feeds, audio, artwork, transcripts, chapters | Relay operator and Cloudflare, in transit | No | No |
| Your feed key | Relay operator and Cloudflare, in transit | No | Not confirmed, so treat it as kept |
| The listening device's IP address and app name | Relay operator and Cloudflare, in transit | No | A sample, up to 31 days |
| The request path (your address token and a scrambled show ID) | Relay operator and Cloudflare, in transit | No | A sample, up to 31 days |
| Request, byte, and connected-time totals for your server | Relay operator | 30 days | No |
| A scrambled form of your server's IP address | Relay operator | Until your server has been away 90 days | No |

The path shows which episodes are fetched and when, which is a record of listening habits. Whoever holds a feed's key can fetch that feed until you regenerate the key. The relay operator can view Cloudflare's sample.

Show names are kept out of remote addresses. Each one is replaced with a hash made with a key that never leaves your server. The feed still passes through, so the names are visible in the traffic.

### What your server receives

Your server receives the listener's address and app name. It writes the address to its access log and to a warning when a feed key is rejected. It does not log or store the app name.

### Other users

Access to your feeds requires their address and a valid feed key.

- Your address contains a random 64-character token.
- Each show's address is scrambled with a key that never leaves your Audicle.
- The feed key is required on every request.
- The relay has no public list or search of servers.

### Where a feed address is more likely to leak

Your podcast app is the more likely place. This is true with any public address, including a tunnel or reverse proxy.

- Some podcast apps send your feed address to their servers, which fetch the feed for you. That company then retains the full address, key included.
- Some of those services list feeds that users add.
- Sharing an episode from a podcast app can share the audio address, key included.

If a feed address leaks, regenerate that feed's key: in Settings > Publishing > Feeds, open the feed and select **Regenerate key** under Access key. Each feed has its own key, so the other feeds retain their addresses.

### When to choose something else

In these cases, run your own relay, or use a tunnel or VPN that you control to reach the server:

- You relay paid or private podcasts.
- You use local feeds made from your own audio files.
- You do not want anyone outside your home to have a record of what you listen to.

A relay that you run yourself removes the operator from the list above. The traffic still passes through Cloudflare.

### Rules for the official relay

Do not share a remote address publicly. It is for your listening and for people you have deliberately given a feed key.

The relay's pages are the authority on these points: [privacy and retention](https://github.com/ttlequals0/Culvert/blob/main/docs/privacy.md) and [acceptable use](https://github.com/ttlequals0/Culvert/blob/main/docs/acceptable-use.md). Read both before enabling Culvert.

## Requirements

- **Secret encryption.** Culvert stores its address values encrypted. Set `AUDICLE_MASTER_PASSPHRASE` and restart before enabling Culvert, unless a fresh install already generated a key file. Without a key, the Use Culvert switch remains off, and Settings explains how to fix it. See [Secret encryption](secret-encryption.md).
- **Feed keys.** Every request through Culvert requires a feed key, so Culvert requires feed keys. If keys are disabled on the default feed when you enable Culvert, Audicle enables them for every feed. Local feed URLs then gain a key, which changes them once. Re-add them in your apps. Feed keys cannot be disabled while Culvert is enabled. See [Feed keys are required](#feed-keys-are-required).
- **A server that remains on.** When your server is off, remote feeds do not load.

## Turn it on

<p align="center">
  <img src="screenshots/settings-culvert-desktop.png" alt="Settings, Culvert section, desktop" width="600">
</p>

1. Open Settings > Services > Culvert.
2. Switch **Use Culvert** on.
3. Read the prompt, **Turn on Culvert?** The prompt explains that the feed address becomes public through the relay and that feeds and audio pass through it. The prompt states that the official relay retains no copy and no record of what you listen to, while another relay's operator determines what it retains. The prompt also states that the server must remain on and, if feed keys are off, that they will be enabled and local feed URLs will change once. It links to the acceptable use policy and the privacy statement.
4. Select **Turn on Culvert**. Audicle creates the address and connects. The worker detects the switch within 5 seconds.
5. Wait for the status to read Connected. The status block displays the state, the last connection time when not connected, and the last error. Settings never displays the relay address or its token.
6. In Settings > Publishing > Feeds and on the Feed page, each feed row now includes a **Copy URL** menu and a QR button. The menu contains **Copy local feed** and **Copy remote feed**.

Give podcast apps the remote feed URL when they run outside your network. Continue to use the local feed URL within your network.

The first-run setup page can also enable Culvert. Its Culvert relay choice displays the same notice and a **Turn on Culvert and continue** button, and nothing is enabled before you select it.

## The remote address

Each feed has a remote feed address alongside its local address. It has the following shape:

```
https://culvert.minuspod.app/r/<address token>/rss/<hashed show name>.xml?key=<feed key>
```

The address token is the same for every feed on this server and is created on first use. Treat a remote address like a password: the token and the key are both in it.

- **Copy URL and QR.** Each feed row includes a single **Copy URL** control and a QR button. If the feed has a remote address, **Copy URL** is a menu: **Copy local feed** copies the local address, and **Copy remote feed** copies the remote address. The QR button opens an **Add to your phone** popup for the remote address. If the relay has an add page, the code opens it. Scan it with the phone's camera, then select your podcast app on that page. The feed address remains after the `#` in the link, so the relay does not receive it in the page request. A subscription button can pass the address to the selected app or service. Otherwise, the popup prompts you to indicate whether the phone is an iPhone or iPad or an Android phone, then displays a code for the subscribe link. **Copy link** in the popup copies the plain remote address as a fallback. On Android, the link retains the secure `https://` address. Apple Podcasts turns any subscribe link into plain `http://` and would send the feed key in clear text, so on iPhone or iPad, the code contains the `https://` address. Scan the code, copy the address, then, in Apple Podcasts, open Library, open the menu (three dots), select **Follow a Show by URL**, and paste the address. The code and link contain the feed key, so treat a screenshot of either like the address. A feed without a remote address displays a popup with the QR code of its local address and a note about the feed key if the address includes one. Drawing a code sends no network request.
- **Both addresses work.** If a request arrives directly, its links use the local address. If a request arrives through Culvert, its links use the remote address, so the audio and artwork follow the address that the feed was fetched through.
- **Moving a subscription means re-adding it.** A podcast app subscription is a single URL. To move a show between local and remote, re-add it in the app.
- **Feed keys.** Remote requests always require the feed's key. A request without a valid key is rejected with 401.
- **API.** Feed responses include `remote_feed_url` alongside the local URL. See [API](#api).

## Turn it off

Switch **Use Culvert** off. Audicle closes the connection and retains the address.

- Remote URLs stop working while Culvert is disabled. They resume working, unchanged, when you enable Culvert.
- Local feeds are not affected.
- The relay forgets an address that has not connected for its idle period. The relay determines the idle period. After that, the old remote URLs can no longer be used. Enable Culvert before then to retain them.
- Feed keys remain enabled.
- When Culvert is disabled and an address exists, Settings displays the date until which the relay retains the address and the time remaining. If the date is unknown or has passed, the notice indicates this and suggests enabling Culvert to verify the address.

## Reset the address and rotate the secret

The **Address** block in Settings > Services > Culvert appears once an address exists.

- **Reset address** creates a new address. It opens **Reset the Culvert address?** and changes only after **Reset address** is selected in that prompt. Every remote feed URL changes, and podcast apps that use a remote URL stop updating until the feeds are re-added. Local feed URLs do not change. The request is `POST /api/v1/culvert/reset?confirm=true`.
- **Rotate secret** replaces the secret that this server uses to prove it owns the address. It is available when Culvert is enabled and connected, and the label reads **Rotating secret...** until the relay responds. Remote URLs remain the same. The result appears below the buttons: rotated with the time, not connected, failed with a reason, or unknown. Unknown means the relay may already store the new secret, and the next connection settles it. The request is `POST /api/v1/culvert/rotate`.

## Run your own relay

The relay is open source. To use your own, enter its address in the **Relay server** field. Changing the server creates a new address, as described below. **Reset to default** restores the official relay. It is disabled when the official relay is in use. If an address exists, **Reset to default** prompts for confirmation. See the [Culvert repository](https://github.com/ttlequals0/Culvert) for how to deploy one. Whoever runs a relay sets its limits, rules, and privacy practices.

## Known limitations

- The relay operator and Cloudflare can see relayed traffic in transit.
- The official relay runs with daily limits that every user shares, so heavy use by others can slow it or stop it for a time. Limits are best effort.
- Your server must be online. Nothing is served while it is off.
- Resetting the address, or changing the relay server, breaks every remote subscription.
- A subscription moved between local and remote must be re-added in the podcast app.

## Feed keys are required

Enabling Culvert enables feed keys for every feed because the remote address is public.

- Each feed's "Require a key" switch is shown on and cannot be turned off while Culvert is enabled.
- A feed whose override was set to off is returned to the default, which is on.
- A request to turn a key off while Culvert is enabled is rejected with 409 and a message.
- Disabling Culvert leaves keys on. Turning them off afterward is a separate step.
- Requests that arrive through the relay never receive the logged-in admin exemption. They always require the key.

Local URLs gain a key as well, so a subscription made before you enabled Culvert requires the new URL.

## Change the relay server

Settings > Services > Culvert > Relay server accepts an HTTPS URL with a host and no path, such as `https://relay.example.com`. Use the final address. Audicle rejects redirects to keep the relay credentials on the server that you chose.

A different relay requires a new address. If an address exists, Audicle opens **Change the relay server?** before switching, or **Reset the relay server to the default?** for the default relay. Every remote feed URL changes. Add the new URLs to your podcast apps to continue receiving updates. The old server forgets the old address automatically. Audicle switches servers only after you confirm. `PUT /api/v1/culvert` with a new `server_url` returns 409 unless `confirm` is `true`.

## Limits

| Limit | Value |
| --- | --- |
| Request methods | GET and HEAD |
| Request header size | 8192 characters per header |
| Response chunk size | up to 1 MiB, 256 KiB by default |
| Concurrent streams | up to 16 |
| Window per stream | up to 8 MiB |

The relay also sets limits per instance, such as a daily request count and traffic volume. When the relay applies them, the status reads Limited and Audicle retries automatically.

## Backups

The address and secret are stored in the database. Restoring an outdated backup restores the outdated address. If the relay no longer recognizes the address, the status displays Secret rejected or Address lost.

## Troubleshooting

| Status | Meaning | What to do |
| --- | --- | --- |
| Connecting | Opening the connection | Wait a few seconds |
| Connected | Working | Nothing |
| Reconnecting | The connection dropped | Wait. Act only if it persists |
| Offline | The relay cannot be reached | Check this server's internet access and the relay server setting |
| Limited | The relay is limiting this instance | Wait. Audicle retries |
| Address lost | The relay no longer has this address | Audicle does not create a new one. Reset the address, then re-add the feeds in the podcast apps |
| Secret rejected | The relay rejected the secret | Often a backup from before a reset or a rotation was restored. Reset the address, which changes every remote URL |
| In use by another instance | Another Audicle is using this address | Turn Culvert off on the other Audicle, or reset the address here |
| Relay version not supported | Audicle and the relay disagree on the version | Update Audicle. It rechecks every hour |
| No status yet | The background worker has not reported | Wait a minute and reload. If it persists, read the server log |

The last error is displayed below the status as a short phrase, for example "the relay answered with status 502".

The same state appears as the **Culvert** row under **System health** in the System status section at the top of Settings. The row is hidden when Culvert is disabled. See [Deployment](DEPLOYMENT.md#system-status).

If a remote URL returns 401, the key is missing or incorrect. Recopy the URL from Feeds.

## API

| Route | Use |
| --- | --- |
| `GET /api/v1/culvert` | State, status, `rotation`, `identity_exists`, `crypto_ready`, `feed_auth_enabled`, `server_url`, and `default_server_url`. The response includes no address, route token, secret, or slug key |
| `PUT /api/v1/culvert` | Set `enabled`, `server_url`, and `confirm`. The response adds `feed_auth_turned_on`, true when the change enabled feed keys |
| `POST /api/v1/culvert/rotate` | Replace the secret; remote URLs remain the same |
| `POST /api/v1/culvert/reset?confirm=true` | Create a new address; every remote URL changes |

`CULVERT_ENABLED` and `CULVERT_SERVER_URL` are saved via these routes, not the generic settings form. See [Environment variables](environment-variables.md).

[< Documentation](README.md)
