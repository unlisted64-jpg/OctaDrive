# OctaDrive

OctaDrive puts two cars on one Home Assistant dashboard. Each driver signs in with their own MG iSMART account and chooses who can see their car. Sharing a battery reading doesn’t give anyone a key.

[Install on Home Assistant OS](HOME_ASSISTANT.md) · [Set up shared door access](HOME_ASSISTANT.md#sharing-the-mg4-and-im6)

## Which connection should I use?

- **Direct** connects Home Assistant to MG’s UK/EU service. It can show the last reported charge, range and charging state. Locking and unlocking are optional and require permission from both the owner and MG.
- **MQTT** reads entities from an existing SAIC gateway. It never sends vehicle commands.

There’s no OctaDrive account or hosted backend. Both modes still depend on MG’s cloud.

## What’s tested?

The first two profiles are the 2023 MG4 Trophy and the IM6 Launch Edition. Tests use simulated responses, so live support for each car is still unconfirmed.

Open [garage.html](garage.html) for the original offline demo. It uses sample cars and resets when you reload. The Home Assistant dashboard uses [octadrive-card.js](octadrive-card.js) instead.
