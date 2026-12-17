# OctaDrive for Home Assistant OS · 0.1.0 preview

Each vehicle needs a working iSMART connection through the independent [SAIC MQTT gateway](https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway). Check its compatibility and security before entering credentials. Selecting a model in OctaDrive labels a profile. It cannot enable functions that the gateway does not expose. Neither UK trim has been tested on a real vehicle.

## Before connecting either car

1. Use a trusted Home Assistant OS installation. Give each driver a separate login and [enable MFA](https://www.home-assistant.io/docs/authentication/multi-factor-auth/). Keep admin access limited. If others can read the original MQTT entities, OctaDrive cannot hide those entities from them. Use a separate trusted instance if that is unacceptable.
2. Use HTTPS with a trusted certificate even on the LAN. Block direct HTTP access and keep MQTT and Home Assistant ports off the public internet. Use a VPN for remote access alongside HTTPS. For proxies, trust only your own proxy, strip untrusted forwarding headers and secure the backend hop. The integration checks the scheme Home Assistant reports. This cannot prove every hop uses TLS.
3. Configure a private broker and [Home Assistant MQTT](https://www.home-assistant.io/integrations/mqtt/) with verified TLS. Disable anonymous access and plaintext listeners. Give the gateway and Home Assistant different credentials. Restrict broker permissions to required topics. Block Home Assistant publishing to vehicle command topics if only monitoring. Do not grant other clients broad topic access. Topics can contain account names and VINs.
4. Follow the [SAIC Home Assistant app instructions](https://github.com/SAIC-iSmart-API/saic-home-assistant-addon) for the gateway. Select the EU service for UK accounts, configure MQTT discovery and verify the broker CA and hostname. If the installed gateway cannot validate TLS, stop before adding real accounts. Never use a public test broker. The gateway may offer controls independently of OctaDrive and may affect an existing iSMART session.
5. Use only accounts authorised by each owner. Verify that each car appears as a separate MQTT device with a working SoC percentage sensor. If the cars use separate accounts, use supported separate gateway configurations or instances with distinct client IDs and topic prefixes. Do not substitute credentials from the other account. If the IM6 is missing, verify gateway support before proceeding with it.
6. Protect gateway configuration, retained MQTT data, logs, HA storage and recorder history. They may contain secrets or location even though OctaDrive never requests GPS. Use protected storage and [encrypted backups](https://www.home-assistant.io/more-info/backup-emergency-kit/) with the recovery key stored separately. Backup encryption does not encrypt the running system. Review physical access, host storage encryption and account permissions before onboarding. Do not post logs, tokens or VINs to GitHub.

## Install from the integration branch

1. Back up Home Assistant. Copy the folder `custom_components/octadrive` including translations to `/config/custom_components/octadrive`. Copy `octadrive-card.js` to `/config/www/octadrive-card.js`. Only put the JavaScript in www, which is publicly readable. Restart Home Assistant.
2. In **Settings → Devices & services → Add integration**, select **OctaDrive**. Choose **MG4 Trophy (2023)** and both personal logins. Select the MQTT device's SoC sensor. Optionally select electric range, interior temperature, charging state and door lock from the same device. Save.
3. Repeat with **IM6 Launch Edition** and that car's own entities. Leave missing fields blank. To change the viewer list or mappings, remove that OctaDrive entry and add it again. Disable a compromised account immediately and revoke its sessions.
4. Enable advanced mode in your profile if needed. In **Settings → Dashboards → Resources**, add `/local/octadrive-card.js?v=1` as a JavaScript module. Add a manual dashboard card with this YAML.

```yaml
type: custom:octadrive-garage
```

5. Open the HTTPS dashboard from both accounts. Compare the battery readings against the correct source entities. Check a third unselected account sees no vehicles in the card and independently check its permissions on the source entities. Treat all readings as last known, especially lock status. A timestamp indicates an HA update, not a fresh reading from the vehicle.

## Data boundary and tests

The card calls the authenticated Home Assistant route `GET /api/octadrive/garage` every 30 seconds while mounted. Refresh reads HA memory only. The route checks HTTPS, active non-system user, per-car viewer IDs and entity read permissions. Responses request no caching. It returns only a model label and available values with timestamps. Range uses miles and cabin temperature uses Celsius. No location, VIN, source names, tokens, remote commands, analytics or separate state history are included. HA stores model, local device and registry references, and allowed user IDs in config entries. Admins and installed code with host access remain trusted.

Run `python -m pytest -q test_octadrive.py` in a Linux environment with Home Assistant Core 2026.12.2, pytest and pytest-asyncio. The tests use synthetic HA states and mocked account, device and request contexts. They do not validate a live TLS deployment, broker, gateway or car.
