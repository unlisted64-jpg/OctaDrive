// A read-only Home Assistant dashboard card. No external libraries or storage.
class OctaDriveGarage extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.sequence = 0;
  }

  setConfig() {}
  getCardSize() { return 5; }

  set hass(next) {
    const changed = this.ha?.connection !== next.connection ||
      this.ha?.user?.id !== next.user?.id || this.ha?.connected !== next.connected;
    this.ha = next;
    if (changed && this.isConnected) this.refresh();
  }

  connectedCallback() {
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 30000);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
    this.sequence++;
    this.shadowRoot.replaceChildren();
  }

  async refresh() {
    const sequence = ++this.sequence;
    if (location.protocol !== "https:") {
      this.render("Open Home Assistant over HTTPS to view your vehicles.");
      return;
    }
    if (!this.ha?.user || !this.ha.connected) {
      this.render("Waiting for Home Assistant");
      return;
    }
    if (this.user !== this.ha.user.id) this.render("Loading garage");
    this.user = this.ha.user.id;
    let timeout;
    try {
      const cars = await Promise.race([
        this.ha.callApi("GET", "octadrive/garage"),
        new Promise((_, reject) => { timeout = setTimeout(reject, 10000); })
      ]);
      if (sequence === this.sequence) {
        this.render(cars.length ? "" : "No vehicles available to this account.", cars);
      }
    } catch {
      if (sequence === this.sequence) this.render("OctaDrive unavailable");
    } finally {
      clearTimeout(timeout);
    }
  }

  render(message, cars = []) {
    const root = this.shadowRoot;
    root.replaceChildren();
    const add = (parent, tag, text) => {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = text;
      parent.append(element);
      return element;
    };
    add(root, "style", `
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
    `);
    const panel = add(root, "ha-card");
    const header = add(panel, "header", "OctaDrive");
    add(header, "button", "Refresh").onclick = () => this.refresh();
    if (message) add(panel, "p", message);
    for (const car of cars) {
      const section = add(panel, "section");
      add(section, "h3", car.model);
      for (const [key, label, suffix] of [
        ["battery", "Battery", "%"], ["range", "Range", " mi"],
        ["cabin", "Cabin", " °C"], ["charging", "Charging"], ["locked", "Doors"]
      ]) {
        const item = car.readings[key];
        if (!item) {
          if (key === "battery") add(section, "p", "Battery unavailable");
          continue;
        }
        const row = add(section, "div");
        add(row, "span", label);
        const value = key === "locked" ? (item.value ? "Locked" : "Unlocked") :
          key === "charging" ? (item.value ? "Yes" : "No") : item.value + suffix;
        const cell = add(row, "strong", value);
        add(cell, "small", new Date(item.updated).toLocaleString("en-GB"));
      }
    }
    if (cars.length) add(panel, "p", "Last known states · Times reflect Home Assistant updates. Refresh reads saved states only.");
  }
}
customElements.define("octadrive-garage", OctaDriveGarage);
