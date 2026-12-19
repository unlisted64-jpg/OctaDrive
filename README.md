# OctaDrive · Alpha

OctaDrive puts your MG vehicles on one Home Assistant dashboard. Each driver signs in with their own MG iSMART account and chooses who can see their car. Sharing a battery reading doesn’t give anyone a key.

[Install on Home Assistant OS](HOME_ASSISTANT.md) · [Set up shared door access](HOME_ASSISTANT.md#sharing-the-mg4-and-im6)

## Sign in through Home Assistant Cloud

1. Install or redownload OctaDrive from HACS and restart Home Assistant. Confirm the installed manifest says 0.3.0a4.
2. In **Settings → Devices & services → Add integration → OctaDrive**, choose **Demo garage** to test without an MG account. If you already have a direct profile you can keep it.
3. Enable remote access in Home Assistant Cloud. Copy your HTTPS remote URL and append `/octadrive/app.html`. Open it directly in a browser and choose **Sign in with Home Assistant**. The Android preview also accepts the base address from Cloud.
4. Use your own Home Assistant account. A demo-only installation opens the demo garage. With a direct profile, open **Account → Manage profiles** to connect MG iSMART separately.

A 404 on the app page means the route is missing. Check that the integration is configured and loaded, redownload the main branch and restart. Use the Home Assistant address, never a GitHub Pages URL. Do not send anyone your password, tokens or sign-in redirect URL.

The companion page keeps access tokens in memory. Signing out revokes its session. Reloading requires sign-in again. The public install uses model labels unless a local image pack is installed.

## Install with HACS

**0.3.0a4 is an alpha build.** Back up Home Assistant first. Use Home Assistant 2026.12 or later with HTTPS.

In HACS, open **Custom repositories**, add `https://github.com/unlisted64-jpg/OctaDrive` as an **Integration**, then download **OctaDrive (Alpha)**. Restart Home Assistant and add OctaDrive under **Devices & services**. The [setup guide](HOME_ASSISTANT.md) explains how to add the bundled dashboard card.

## Which connection should I use?

- **Direct** connects Home Assistant to MG’s UK/EU service. It can show the last reported charge, range and charging state. Locking and unlocking are optional and require permission from both the owner and MG.
- **MQTT** reads entities from an existing SAIC gateway. It never sends vehicle commands.

There’s no OctaDrive account or hosted backend. Both modes still depend on MG’s cloud.

## What’s tested?

The first two profiles are the 2023 MG4 Trophy and the IM6 Launch Edition. Tests use simulated responses, so live support for each car is still unconfirmed.

Open [garage.html](garage.html) for the original offline demo. It uses sample cars and resets when you reload. The Home Assistant dashboard uses [octadrive-card.js](custom_components/octadrive/octadrive-card.js) instead.

## Record history while the phone is closed

Enable **Record charging and distance in the background** in the direct profile under **Settings → Devices & services → OctaDrive → Configure**. Reconnect MG iSMART after the profile reloads. Home Assistant then checks cached MG reports every ten minutes while the MG session is connected.

The profile owner can see charging stops and distance changes in **Trips → Activity**. **Charging → See all** shows charging stops too. A distance entry can cover several journeys. The recorder can miss events when MG reports are delayed or absent. It does not collect routes.

## Vehicle readings and controls

The dashboard shows the last dated readings from MG. A verified owner can choose **Read cabin and location** to request fresh status. This may wake the car. Precise coordinates appear only after an owner request with a valid dated fix.

Use **Manage profiles** to connect MG iSMART in the Home Assistant session you want to use for controls. A verified owner can confirm a lock or unlock without adding a self-grant. Shared drivers still need both account authorisation and a door grant. Climate and window closing depend on the specific car and MG account. The integration does not send a remote-start or window-lock command.

After updating, restart Home Assistant. If the dashboard still shows an old card, update the dashboard JavaScript resource to /octadrive/octadrive-card.js?v=0.3.0a4 and reload the browser.
