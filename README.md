# OctaDrive

An independent, offline dashboard prototype for UK MG drivers. Open [garage.html](garage.html) in a browser. No installation or account is needed.

Switch between a black 2023 MG4 Trophy and a black IM6 Launch Edition. Each sample vehicle has its own climate and charging settings. Reloading resets the demo.

All readings are simulated. The prototype sends no network requests or vehicle commands. Live support for either trim remains unverified.

## Home Assistant integration preview

See [Home Assistant OS setup](HOME_ASSISTANT.md) for the read-only integration and dashboard card. The integration maps existing SAIC MQTT entities to vehicles and checks each viewer's access. It runs on your Home Assistant instance without an OctaDrive account.

Live readings depend on MG’s iSMART cloud through a separate gateway. The integration does not send commands. The standalone HTML demo is separate from the Home Assistant card. An Android client is planned.

## Development

The dashboard uses plain HTML, CSS and JavaScript. To check a change, adjust the temperature and charging state on one vehicle, switch to the other and verify that its settings are unchanged. Switch back to confirm the first car retained its settings.

Keep credentials, vehicle identifiers, location history, third-party packages and private analysis files out of Git.
