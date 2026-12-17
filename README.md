# OctaDrive

An independent, offline dashboard prototype for UK MG drivers. Open [garage.html](garage.html) in a browser. No installation or account is needed.

Switch between a black 2023 MG4 Trophy and a black IM6 Launch Edition. Each sample vehicle has its own climate and charging settings. Reloading resets the demo.

All readings are simulated. The prototype sends no network requests or vehicle commands. Live support for either trim remains unverified.

## Planned Home Assistant integration

OctaDrive aims to let drivers sign in through their own Home Assistant instance and discover supported cars. The goal is to keep vehicle history, credentials and automations under each household’s control, with no OctaDrive account or central server.

Remote vehicle data and commands would still depend on MG’s iSMART cloud. Home Assistant sign-in and the Android client are planned features.

## Development

The dashboard uses plain HTML, CSS and JavaScript. To check a change, adjust the temperature and charging state on one vehicle, switch to the other and verify that its settings are unchanged. Switch back to confirm the first car retained its settings.

Keep credentials, vehicle identifiers, location history, third-party packages and private analysis files out of Git.
