# OctaDrive · Alpha

OctaDrive puts your MG vehicles on one Home Assistant dashboard. Each driver signs in with their own MG iSMART account and chooses who can see their car. Sharing a battery reading doesn’t give anyone a key.

[Install on Home Assistant OS](HOME_ASSISTANT.md) · [Set up shared door access](HOME_ASSISTANT.md#sharing-the-mg4-and-im6)

## Install with HACS

**0.3.0a1 is an alpha build.** Back up Home Assistant first. Use Home Assistant 2026.12 or later with HTTPS.

In HACS, open **Custom repositories**, add `https://github.com/unlisted64-jpg/OctaDrive` as an **Integration**, then download **OctaDrive (Alpha)**. Restart Home Assistant and add OctaDrive under **Devices & services**. The [setup guide](HOME_ASSISTANT.md) explains how to add the bundled dashboard card.

## Which connection should I use?

- **Direct** connects Home Assistant to MG’s UK/EU service. It can show the last reported charge, range and charging state. Locking and unlocking are optional and require permission from both the owner and MG.
- **MQTT** reads entities from an existing SAIC gateway. It never sends vehicle commands.

There’s no OctaDrive account or hosted backend. Both modes still depend on MG’s cloud.

## What’s tested?

The first two profiles are the 2023 MG4 Trophy and the IM6 Launch Edition. Tests use simulated responses, so live support for each car is still unconfirmed.

Open [garage.html](garage.html) for the original offline demo. It uses sample cars and resets when you reload. The Home Assistant dashboard uses [octadrive-card.js](custom_components/octadrive/octadrive-card.js) instead.
