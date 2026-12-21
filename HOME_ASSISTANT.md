# OctaDrive for Home Assistant OS · 0.3.0a8 alpha

Choose **MG iSMART UK / EU · Direct** to connect without MQTT or a separate gateway. The optional MQTT mode still supports existing installations. This is an unofficial alpha build with read-only access by default. Both models need live verification.

For a first test without car credentials, follow the [Cloud sign-in instructions](README.md#sign-in-through-home-assistant-cloud). The companion page is served directly by the configured integration over HTTPS.

## Alpha 8

Back up Home Assistant before updating through HACS. The dashboard and companion app display miles and psi by default. Android Alpha 12 includes the vehicle images. For the browser app, extract the optional private artwork pack into `/config/` so that `/config/octadrive/vehicle-art.json` exists.

In Android or the browser app, open **Account → MG inbox** in the original session that connected the primary MG account. Alarms and command messages are read only on request. Each category checks the first 30 messages and excludes entries without a matching vehicle identifier. No messages are saved by OctaDrive.

**Vehicle → Tyres → Pressure history** shows up to 200 dated reports from the previous 90 days. Enable background history for the direct profile. Home Assistant checks the MG cache every ten minutes. A report needs a dated pressure value. Older reports are unavailable until MG supplies data. Pausing controls hides pressure history. **Account → Vehicle support** lists readings and available actions without sending a command.

## Install and connect

1. Use a trusted Home Assistant server with working **HTTPS** and separate personal accounts. Enable [multi-factor authentication](https://www.home-assistant.io/docs/authentication/multi-factor-auth/). Back up Home Assistant before installing custom code.
2. Open **HACS → ⋮ → Custom repositories**. Paste `https://github.com/unlisted64-jpg/OctaDrive`, select **Integration**, then **Add**. Find **OctaDrive (Alpha)** in HACS and select **Download**. If a version selector appears, choose the default branch containing the alpha. For a manual install instead, extract the ZIP and merge its `custom_components/octadrive` folder into `/config/custom_components/`. Use only one installation method.
3. Restart Home Assistant. It needs internet access to install [mg-saic-client 0.11.0](https://pypi.org/project/mg-saic-client/0.11.0/). Avoid installing another integration that supplies a conflicting version of the same Python package.
4. In **Settings → Devices & services → Add integration → OctaDrive**, choose **MG iSMART UK / EU · Direct**. Choose a vehicle label, the driver's Home Assistant account and any additional viewers. Repeat for each car. Edit viewers under **Configure**. Saving reloads the profile and clears temporary grants.
5. In **Settings → Dashboards → Resources**, add `/octadrive/octadrive-card.js?v=0.3.0a8` as a JavaScript module. Enable advanced mode in your profile if needed. The integration serves this file directly. When upgrading from 0.2, replace the old /local resource URL and avoid loading both scripts. Reload the dashboard. Add a manual card with this YAML.

```yaml
type: custom:octadrive-garage
```

6. Each owner opens the dashboard over HTTPS using their own Home Assistant login. Choose **Connect MG iSMART** under your vehicle and enter your UK/EU MG email and password. Only use an account you are authorised to access. Do not send credentials, VINs, screenshots of private readings or raw logs to chat or GitHub.
7. One matching vehicle is selected automatically. If more than one is on the account, enter the last six VIN characters to select one. The vehicle label is manual. Check it matches the car on that account before sharing. Wait 30 seconds between attempts. A sign-in may end another iSMART session. Do not run competing integrations on the same MG account.
8. Verify each driver sees only the intended cars, can disconnect only their own, and that an unselected account sees neither. Test with the parked cars before relying on any reading. Disconnect clears the local session, without revoking credentials at MG. Without a saved login you will need to sign in to MG after each restart or reload.

## Pair a second device on your own login

If the dashboard connected MG, open that same dashboard session and choose **Get pairing code**. In Android choose **Account → Manage profiles → Enter pairing code** using the same Home Assistant login. The code expires after two minutes or one attempt. Never share this code with another person. You can also start in Android and enter the code on the dashboard.

The paired session can use your existing vehicle permissions, including location and unlocking. It cannot issue another pairing code or change sharing. Pairing expires after 24 hours, on replacement or when the profile disconnects. **Remove paired device** cancels access. If you lose the initiating device, revoke that device's Home Assistant sessions and reload the integration. Only use a trusted personal device.

## Saved logins and Android devices

Use the current dashboard card or Android Alpha 12. From **Account → Manage profiles**, choose **Connect MG iSMART**. Select **Remember MG login after restarts and updates** if you want Home Assistant to reconnect on startup. Existing connections cannot be saved retroactively. Disconnecting an existing profile clears grants, so check who is using the car first.

Home Assistant stores the email, password, vehicle identifier and original Home Assistant session identifier in an encrypted record. Each profile has a separate random key. Both files live under the private configuration directory in `.storage/octadrive/`, outside the HACS installation. A full copy of that directory can unlock the credentials. Only enable this on a trusted server, keep backups encrypted and [store your recovery key separately](https://www.home-assistant.io/more-info/backup-emergency-kit). Deleting a saved login leaves older backups unchanged.

On setup OctaDrive verifies the original Home Assistant session and signs in once to MG. This may end a different iSMART session. OctaDrive checks the exact car and current MG permissions again. A failed restore, including a service outage, clears the saved login and requires a fresh sign-in. Paired control access, sharing grants and pending commands expire across reloads. A normal MG session expiry also requires signing in again.

**Forget saved login** keeps the current connection open. **Disconnect** clears the current connection and saved login. Pausing controls also forgets the login. Removing the integration entry removes its login files.

**Signed-in Android devices** shows OctaDrive Android sessions for your own Home Assistant user, including sign-in and renewal times. Use the timestamp and the **This device** and **MG connection** labels to identify the session. From another trusted device choose **Sign out device** and confirm. The server revokes that Home Assistant session immediately. If it connected MG, the MG connection and saved login are also cleared. Other users and other apps are unaffected. For a browser session use Home Assistant's own security settings.

Android Alpha 12 checks the session every minute while the signed-in garage is visible and when it returns to the foreground. It clears local records and reminders when it detects revocation. Export records before signing out. A disconnected phone may still display previously loaded information. Remote sign-out cannot erase an offline device or cancel commands already submitted.

## Sharing the MG4 and IM6

**Seeing a car does not grant control.** Use separate HA accounts, unique display names and separate MG accounts. Only use the direct connection for door access. Existing MQTT profiles remain read-only.

1. Confirm each driver has permission from the other owner and that MG itself has authorised the vehicle for the driver's personal account. Check the official iSMART vehicle sharing settings in each direction. Availability varies. A Bluetooth digital key alone may not grant cloud access.
2. Each driver connects their own direct profile on their own trusted device. When the MG account shows multiple vehicles, use the VIN ending for your own primary car. A person with no primary vehicle can use **Shared driver only**. Include them as a viewer on each intended car.
3. In **Settings → Devices & services → OctaDrive → Configure**, set the other viewer for each car. After changing settings, check that each MG profile has reconnected. Use the original device for each MG connection to manage sharing.
4. In **Manage profiles**, choose **Doors only** or **All supported controls, reports and location**. Choose a duration and select **Grant access** beside the correct driver. The second option allows precise GPS requests, climate, charging, schedules, window closing and all other supported car commands. It excludes private history, local records, pairing other people's devices and changing grants. Each owner grants access separately. Revoke before changing an active grant.
5. In the driver's connected browser choose **Lock doors** or **Unlock doors** on the correct car. Only test with permission, while parked, in sight of the car, with a physical key available. Confirm the exact action within 45 seconds. Each request checks the driver's MG vehicle list again. A shared driver must appear as a subaccount for the target VIN. MG may still reject a command. Check the car directly before relying on the result. A submitted request is not proof of the actual lock state.
6. **Revoke access** removes the local vehicle grant. Previously seen reports cannot be recalled. Charging schedules set earlier may continue. Disconnecting the car clears its grants. Restarting Home Assistant also clears grants. Revoke official MG sharing separately if you want to withdraw all access. A command already sent cannot be recalled. For a lost device also revoke its Home Assistant sessions.

Each grant allows both lock and unlock, so grant only to trusted people. The second confirmation is a UI safeguard, not another authentication factor. The API uses a single-use challenge and the driver's existing HA session. Protect that session just as you would your keys. Never share passwords. Do not disable MG security checks if a particular trim or account does not support remote sharing.

## Direct connection limits

The dashboard calls the authenticated Home Assistant garage route. The server signs in to the EU MG service and requests the account's vehicle list and the selected car's saved status. Regular polling uses the saved status only. Door commands are separate, deliberate requests. The card checks Home Assistant every 30 seconds while mounted. An active profile requests an updated MG cache at most once per ten minutes while viewed. Refresh does not force a new vehicle reading.

The saved report can supply battery, range, charging and lock state. Owners also see any cached tyres, windows and other dated equipment readings. Use **Read cabin and location** to request a live report. Missing values stay unknown. The detailed request can also return tyres, windows, individual doors, lights, seats, voltage, odometer and a dated location. The charging management request uses its retrieval time because MG supplies no timestamp for that response. MG's saved readings may be incomplete or old. Treat these as estimates until compared with the vehicle. An account with no dated cache may connect without displaying readings. Direct mode is private to the configured users by default. Optional sensors follow normal Home Assistant permissions and may be recorded in history. Each Home Assistant driver has one direct slot. Use separate authorised MG accounts. Phone-only, MFA challenge and non-EU MG sign-ins are not implemented.

## Charging and comfort

**Account → More car controls** groups available commands. Commands require the original Home Assistant session that connected MG or its paired device. On supported cars, review an A/C temperature, seat level, battery target, AC current, battery heater or charging window. The schedule uses the vehicle’s local clock. Check the charger and cable ratings before changing current. A submitted request still needs verification at the car. Bluetooth keys, remote start, window locking and vehicle-to-load control are unavailable.

Enable **Record charging and distance in the background** under **Settings → Devices & services → OctaDrive → Configure** on each direct profile. Check the MG connection after the reload. In **Charging → Charging insights**, check the recording status. Home Assistant polls saved reports every ten minutes while connected and keeps up to 200 observations over 90 days. A distance entry can cover several journeys and reports can be missed in gaps.

## Privacy boundary

The password passes through your Home Assistant server to authenticate with the unofficial MG client. OctaDrive stores no MG password, VIN or session token in config entries. The label and selected HA user IDs are saved. The MG client holds the session, email and selected vehicle reference in memory. The normal garage refresh excludes GPS. The verified owner or a driver with a full vehicle grant can explicitly request a dated position. Each command checks the requesting driver’s own MG account and VIN. Detailed readings expire after five minutes. Android asks before passing the position to a map app. The optional history recorder keeps charge observations and distance changes on the Home Assistant server, without route coordinates. No OctaDrive cloud service receives data.

Use a valid trusted TLS certificate, block insecure HTTP and keep the server off the public internet. Use a VPN alongside HTTPS away from home. Only trust proxies you operate, strip untrusted forwarded headers and secure the backend hop. The integration checks the scheme reported by Home Assistant. It cannot enforce encryption beyond that boundary. Disable request-body logging, tracing and debug captures. Administrators, custom cards, other code on your server and devices with active sessions remain trusted. Protect the host and use [encrypted backups](https://www.home-assistant.io/more-info/backup-emergency-kit/). Backup encryption does not encrypt the running system.

## Optional existing MQTT setup

If you already run the [SAIC MQTT gateway](https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway), select **Existing SAIC MQTT device** in step 4. Map one device's SoC sensor and optional range, cabin, lock and charging entities. Select both viewers per car. This route reads HA states and checks source permissions. The OctaDrive viewer list cannot hide the original entities from existing HA users. Use a private [TLS-verified broker](https://www.home-assistant.io/integrations/mqtt/) with separate credentials and restricted topic access. Avoid plaintext listeners and public brokers. Secure retained messages, logs, gateway credentials and history separately.

## Tests

Use Python 3.14 with Home Assistant Core 2026.12.2, mg-saic-client 0.11.0, pytest and pytest-asyncio. Run `python -m pytest -q`. These tests use synthetic data. They do not verify your network, the live MG service or either vehicle.
