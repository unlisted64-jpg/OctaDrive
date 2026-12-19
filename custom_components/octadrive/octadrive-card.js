const GARAGE_API = "octadrive/garage";
const CARD_COMMANDS = {
  start_ac:"Start A/C", stop_ac:"Stop A/C", ventilate:"Fan only",
  defrost:"Front defrost", rear_on:"Rear heat on", rear_off:"Rear heat off",
  wheel_on:"Wheel heat on", wheel_off:"Wheel heat off",
  start_charge:"Start charging", stop_charge:"Stop charging",
  close_windows:"Close door windows", read_details:"Read cabin and location",
};
class OctaDriveGarage extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.sequence = 0;
  }

  setConfig(config) {
    this.demoOnly = config.demo === true;
  }
  getCardSize() {
    return 5;
  }

  set hass(next) {
    const changed =
      this.ha?.connection !== next.connection ||
      this.ha?.user?.id !== next.user?.id ||
      this.ha?.connected !== next.connected;
    this.ha = next;
    if (changed && this.isConnected) {
      this.details = null;
      this.editing = false;
      this.refresh();
    }
  }

  connectedCallback() {
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 30000);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
    this.editing = false;
    this.sequence++;
    this.details = null;
    this.shadowRoot?.replaceChildren();
  }

  async refresh() {
    if (this.editing) return;
    const sequence = ++this.sequence;
    if (location.protocol !== "https:") {
      this.render("Open Home Assistant over HTTPS to view your vehicles.");
      return;
    }
    if (!this.ha?.user || this.ha.connected === false || typeof this.ha.callApi !== "function") {
      this.render("Waiting for Home Assistant");
      return;
    }
    if (this.user !== this.ha.user.id) this.render("Loading garage");
    this.user = this.ha.user.id;
    let timeout;
    try {
      const cars = await Promise.race([
        this.ha.callApi("GET", this.demoOnly ? GARAGE_API + "?demo=1" : GARAGE_API),
        new Promise((_, reject) => {
          timeout = setTimeout(reject, 35000);
        }),
      ]);
      if (sequence === this.sequence) {
        const selected = cars.filter((car) => !!car.demo === this.demoOnly);
        this.render(
          selected.length
            ? ""
            : this.demoOnly
              ? "Add Demo garage in OctaDrive settings."
              : "No vehicles available to this account.",
          selected,
        );
      }
    } catch {
      if (sequence === this.sequence) this.render("OctaDrive unavailable");
    } finally {
      clearTimeout(timeout);
    }
  }

  async post(data) {
    if (location.protocol !== "https:") throw new Error("HTTPS required");
    if (typeof this.ha.fetchWithAuth !== "function")
      return this.ha.callApi("POST", GARAGE_API, data);
    const response = await this.ha.fetchWithAuth("/api/" + GARAGE_API, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      redirect: "error",
      cache: "no-store",
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error("Home Assistant rejected the request");
    return response.json();
  }

  connectionPanel(section, car, add) {
    const labels = {
      disconnected: "MG account disconnected",
      connected: "Last report from MG",
      no_data: "Connected · No dated status available",
      offline: "MG status unavailable",
    };
    add(section, "p", labels[car.connection] || "No connection");
    if (car.controlReason) add(section, "p", car.controlReason);
    if (car.drivers) {
      add(section, "button", car.paused ? "Resume controls" : "Pause all controls").onclick =
        () => this.doorAction(car, null, car.paused ? "resume" : "pause");
    }
    if (car.drivers && !car.paused) {
      add(section, "p", "Who can lock and unlock this car for the next hour?");
      for (const driver of car.drivers) {
        const row = add(section, "div");
        add(row, "span", driver.name);
        add(row, "button", driver.allowed ? "Revoke access" : "Allow door access").onclick =
          () => this.doorAction(car, driver);
      }
    }
    if (car.doors) {
      const row = add(section, "div");
      for (const door of ["lock", "unlock"]) {
        add(row, "button", door === "lock" ? "Lock doors" : "Unlock doors").onclick = () =>
          this.doorAction(car, null, door);
      }
    }
    if (!car.paused && Array.isArray(car.commands)) {
      for (const command of car.commands) {
        if (CARD_COMMANDS[command])
          add(section,"button",CARD_COMMANDS[command]).onclick = () => this.doorAction(car,null,command);
      }
    }
    if (car.owner) this.accountPanel(section, car, add);
  }

  accountPanel(section, car, add) {
    const button = add(
      section,
      "button",
      car.connection === "disconnected" ? "Connect MG iSMART" : "Disconnect",
    );
    button.onclick = async () => {
      if (this.editing) return;
      this.editing = true;
      const sequence = ++this.sequence;
      button.remove();
      const message = add(section, "p", "");
      const submit = async (data) => {
        if (sequence !== this.sequence || location.protocol !== "https:") return;
        section.querySelectorAll("input,button").forEach((el) => el.remove());
        message.textContent = "Updating connection…";
        try {
          const { status } = await this.post(data);
          if (sequence !== this.sequence) return;
          if (["disconnected", "connected", "no_data"].includes(status)) {
            this.editing = false;
            await this.refresh();
            return;
          }
          message.textContent =
            {
              wait: "Wait 30 seconds between sign-in attempts.",
              invalid: "Check your email, password and optional VIN ending.",
              choose: "More than one car found. Enter the last six VIN characters.",
              missing: "No matching vehicle found on this account.",
            }[status] || "Could not read MG data. Check account and EU service availability.";
        } catch {
          message.textContent = "Check the secure Home Assistant connection.";
        }
        add(section, "button", "Back").onclick = cancel;
      };
      const cancel = () => {
        this.editing = false;
        this.refresh();
      };
      if (car.connection !== "disconnected") {
        await submit({ action: "disconnect" });
        return;
      }
      message.textContent =
        "Home Assistant will sign you in to MG. This may sign you out of iSMART. You’ll need to sign in again after a restart.";
      const input = (label, type) => {
        const field = add(section, "input");
        field.type = type;
        field.placeholder = label;
        field.setAttribute("aria-label", label);
        field.autocomplete = "off";
        return field;
      };
      const email = input("MG account email", "email");
      const password = input("MG password", "password");
      const suffix = car.driverOnly
        ? null
        : input("Last 6 VIN characters if multiple cars", "text");
      add(section, "button", "Sign in to MG").onclick = () => {
        const data = {
          action: "connect",
          email: email.value.trim(),
          password: password.value,
          suffix: suffix?.value.trim() || "",
        };
        password.value = "";
        submit(data);
      };
      add(section, "button", "Cancel").onclick = cancel;
    };
  }

  async doorAction(car, driver, door) {
    if (this.editing || location.protocol !== "https:") return;
    this.editing = true;
    const sequence = ++this.sequence;
    const send = (action, extra) => this.post({ target: car.target, action, ...extra });
    try {
      let result;
      if (door === "pause" || door === "resume") {
        if (
          !window.confirm(
            "Clear shared permissions and " + door + " controls for " + car.model + "?",
          )
        )
          return;
        result = await send(door, {});
      } else if (driver) {
        const question = driver.allowed
          ? "Revoke door controls for " + driver.name + " on " + car.model + "?"
          : "Allow " +
            driver.name +
            " to physically lock and unlock " +
            car.model +
            " for one hour? They also need their own MG permission.";
        if (!window.confirm(question)) return;
        result = await send(driver.allowed ? "revoke" : "grant", { driver: driver.key });
      } else {
        const prepared = await send("prepare", { door });
        if (sequence !== this.sequence) return;
        if (prepared.status !== "confirm" || !prepared.nonce) {
          window.alert("Door access unavailable. Refresh and check permissions.");
          return;
        }
        const word = CARD_COMMANDS[door] ? "SEND" : door.toUpperCase();
        const action = CARD_COMMANDS[door] || door + " doors";
        const instruction = door === "read_details"
          ? "This requests fresh status and may wake the car."
          : door === "close_windows"
            ? "Check the parked car and make sure all windows are clear."
            : "Check the parked vehicle is safe.";
        if (
          window.prompt(
            action + " on " + car.model + ". " + instruction +
            " Type " + word + " to confirm within 45 seconds."
          ) !== word
        )
          return;
        result = await send("confirm", { door, nonce: prepared.nonce });
      }
      if (sequence !== this.sequence || result.status === "updated") return;
      if (result.status === "reported") {
        this.details = {target:car.target, readings:result.readings, location:result.location, expires:Date.now()+300000};
        return;
      }
      window.alert(
        {
          submitted: "Request submitted. Check the result at the vehicle.",
          denied: "Permission denied or confirmation expired.",
          wait: "Wait at least 30 seconds between door requests.",
          mg_access: "Your MG account does not show the required access for this vehicle.",
          unavailable: "MG account verification unavailable. No door command sent.",
          unsupported: "The connected MG client does not support this request.",
        }[result.status] || "Outcome unknown. Check the car directly before retrying.",
      );
    } catch {
      window.alert("Connection interrupted. Check the car and permissions before retrying.");
    } finally {
      if (sequence === this.sequence) {
        this.editing = false;
        this.refresh();
      }
    }
  }

  render(message, cars = []) {
    const root = this.shadowRoot;
    if (!root) return;
    root.replaceChildren();
    const add = (parent, tag, text) => {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = text;
      parent.append(element);
      return element;
    };
    add(
      root,
      "style",
      `
      ha-card {display:block; padding:20px}
      header,div {display:flex; align-items:center; justify-content:space-between; gap:10px}
      header {font-size:20px; font-weight:600}
      section {border-top:1px solid var(--divider-color); margin-top:18px}
      h3 {font-size:16px; margin:16px 0 10px}
      div {padding:5px 0}
      small,p {color:var(--secondary-text-color)}
      strong {text-align:right; font-variant-numeric:tabular-nums}
      small {display:block; font-size:12px; font-weight:400}
      button {color:var(--primary-color); background:none; border:0; cursor:pointer; padding:10px}
      input {box-sizing:border-box; display:block; width:100%; color:inherit;
        font:inherit; padding:12px; margin:8px 0; background:transparent;
        border:1px solid var(--divider-color); border-radius:8px}
    `,
    );
    const panel = add(root, "ha-card");
    const header = add(panel, "header", "OctaDrive · Alpha");
    add(header, "button", "Refresh").onclick = () => this.refresh();
    if (message) add(panel, "p", message);
    for (const car of cars) {
      const section = add(panel, "section");
      add(section, "h3", car.model);
      if (car.connection) this.connectionPanel(section, car, add);
      if (car.driverOnly) continue;
      const details = car.target && this.details?.target === car.target
        && this.details.expires > Date.now() ? this.details : null;
      if (details) {
        const fix = details.location;
        add(section,"p", fix ? "Location · "+fix.latitude+", "+fix.longitude+" · "+
          new Date(fix.updated).toLocaleString("en-GB") : "MG did not report a dated GPS fix.");
      }
      for (const [key, label, suffix] of [
        ["battery", "Battery", "%"],
        ["range", "Range", " mi"],
        ["cabin", "Cabin", " °C"],
        ["charging", "Charging"],
        ["locked", "Doors"],
      ]) {
        const item = details?.readings?.[key] || car.readings?.[key];
        if (!item) {
          add(section, "p", label + " not reported");
          continue;
        }
        const row = add(section, "div");
        add(row, "span", label);
        const value =
          key === "locked"
            ? item.value
              ? "Locked"
              : "Unlocked"
            : key === "charging"
              ? item.value
                ? "Yes"
                : "No"
              : item.value + suffix;
        const cell = add(row, "strong", value);
        add(cell, "small", new Date(item.updated).toLocaleString("en-GB"));
      }
    }
    if (cars.length)
      add(
        panel,
        "p",
        "Last known states only · Times come from MG or Home Assistant. Values may be stale.",
      );
  }
}
customElements.define("octadrive-garage", OctaDriveGarage);
