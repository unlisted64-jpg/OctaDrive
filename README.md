# OctaDrive · Alpha

OctaDrive puts your MG vehicles on one Home Assistant dashboard. Each driver signs in with their own MG iSMART account and chooses who can see their car. Sharing a battery reading doesn’t give anyone a key.

[Install on Home Assistant OS](HOME_ASSISTANT.md) · [Set up shared vehicle access](HOME_ASSISTANT.md#sharing-the-mg4-and-im6)

## Sign in through Home Assistant Cloud

1. Download OctaDrive from `main` in HACS and restart Home Assistant. Check that the installed manifest says `0.3.0a8`.
2. In **Settings → Devices & services → Add integration → OctaDrive**, choose **Demo garage** to test without an MG account. If you already have a direct profile you can keep it.
3. Enable remote access in Home Assistant Cloud. Copy your HTTPS remote URL and append `/octadrive/app.html`. Open it directly in a browser and choose **Sign in with Home Assistant**. The Android preview also accepts the base address from Cloud.
4. Use your own Home Assistant account. A demo-only installation opens the demo garage. With a direct profile, open **Account → Manage profiles** to connect MG iSMART separately.

A 404 on the app page means the route is missing. Check that the integration is configured and loaded, redownload the main branch and restart. Use the Home Assistant address, never a GitHub Pages URL. Do not send anyone your password, tokens or sign-in redirect URL.

The companion page keeps access tokens in memory. Signing out revokes its session. Reloading requires sign-in again. The public install uses model labels unless a local image pack is installed.

## Public releases through HACS

Alpha 8 shows distance in miles and tyre pressure in psi. The companion app lets you change those defaults in Account → App appearance, units & privacy.

**0.3.0a8 is an alpha build.** Back up Home Assistant first. Use Home Assistant 2026.12 or later with HTTPS.

In HACS, open **Custom repositories**, add `https://github.com/unlisted64-jpg/OctaDrive` as an **Integration**, then download **OctaDrive (Alpha)**. Restart Home Assistant and add OctaDrive under **Devices & services**. The [setup guide](HOME_ASSISTANT.md) explains how to add the bundled dashboard card.

If you already have the dashboard card, edit its existing JavaScript resource to `/octadrive/octadrive-card.js?v=0.3.0a8` and reload the dashboard. Use Android Alpha 12 or the updated card for saved logins and device management.

## Remembering your MG login

In **Account → Manage profiles → Connect MG iSMART**, select **Remember MG login after restarts and updates** before you sign in. This is optional. Each driver makes their own choice. The encrypted login and key live on your Home Assistant server. Protect your backups and only use this on a server you trust.

Open **Signed-in Android devices** on the dashboard to sign out another OctaDrive app on your own account. Signing out the phone that connected MG also disconnects that profile and removes its saved MG login. [How saved logins and sign-out work](HOME_ASSISTANT.md#saved-logins-and-android-devices)

## Controls and history

In the Android app, sign in and open **Account → Manage profiles**. Connect the MG account that owns the car. **Vehicle → Read cabin and location** and **Charging → Read charging details** are separate requests that can wake the car. The normal refresh only checks the last saved report. Vehicle equipment and MG account permissions determine what works.

If Android says that MG is connected in another session, choose **Get pairing code** where you connected MG. Open **Account → Manage profiles → Enter pairing code** in the app with the same Home Assistant user. This links one other device for up to 24 hours. Never send the code to another driver.

For separate accounts, each driver needs their own Home Assistant user and MG iSMART login. The owner can grant **Doors only** or **All supported controls, reports and location** for up to 24 hours. The second choice includes unlocking and precise location. MG must authorise the driver for the selected vehicle. Each owner chooses independently. [Follow the sharing instructions](HOME_ASSISTANT.md#sharing-the-mg4-and-im6). Bluetooth digital keys, remote start and window locking are unavailable.

To collect charging and distance observations when your phone is closed, open the direct profile in **Settings → Devices & services → OctaDrive → Configure**. Enable background history, check the MG connection after the profile reloads and check **Charging → Charging insights**. Home Assistant checks saved reports every ten minutes while connected and stores the latest 200 observations for up to 90 days. It does not record your route.

Owners can see charging stops and distance changes in **Trips → Activity**. A distance entry can cover several journeys. Delayed or missing MG reports can leave gaps.

## Which connection should I use?

- **Direct** connects Home Assistant to MG’s UK/EU service. It can show the last reported charge, range and charging state. Locking and unlocking are optional and require permission from both the owner and MG.
- **MQTT** reads entities from an existing SAIC gateway. It never sends vehicle commands.

There’s no OctaDrive account or hosted backend. Both modes still depend on MG’s cloud.

## What’s tested?

The first two profiles are the 2023 MG4 Trophy and the IM6 Launch Edition. Tests use simulated responses, so live support for each car is still unconfirmed.

Open [garage.html](garage.html) for the original offline demo. It uses sample cars and resets when you reload. The Home Assistant dashboard uses [octadrive-card.js](custom_components/octadrive/octadrive-card.js) instead.
