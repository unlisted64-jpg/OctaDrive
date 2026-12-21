const GARAGE_API = "octadrive/garage";
const CARD_COMMANDS = {
  read_charge:"Read charging details", flash_lights:"Flash lights only",
  current_6:"6 A", current_8:"8 A", current_16:"16 A", current_max:"Maximum",
  battery_heat_on:"Start battery heating", battery_heat_off:"Stop battery heating",
  schedule_charge:"Set charging schedule", schedule_off:"Clear charging schedule and reset stored times",
  start_charge: "Start charging",
  stop_charge: "Stop charging",
  start_ac: "Start A/C",
  stop_ac: "Stop A/C",
  defrost: "Front defrost",
  ventilate: "Ventilate",
  rear_on: "Rear heat on",
  rear_off: "Rear heat off",
  wheel_on: "Wheel heat on",
  wheel_off: "Wheel heat off",
  close_windows: "Close door windows",
  read_details: "Read cabin and location",
};
for (let t=17;t<=28;t++) CARD_COMMANDS["ac_"+t]="Start A/C at "+t+" °C";
for (let p=40;p<=100;p+=10) CARD_COMMANDS["target_"+p]="Set charge limit to "+p+"%";
for (const side of ["left","right"]) for (let level=0;level<=3;level++)
  CARD_COMMANDS["seat_"+side+"_"+level]="Front "+side+" heat · "+(level||"Off");
class OctaDriveGarage extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.sequence = 0;
    this.demoOnly=false;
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
    clearTimeout(this.expireTimer);
    this.editing = false;
    this.sequence++;
    this.details = null;
    this.shadowRoot?.replaceChildren();
  }

  async refresh() {
    if (this.editing || this.shadowRoot?.activeElement?.matches("select,input")) return;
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
        this.onGarageRefresh?.(selected);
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

  async pairDevice(car, action) {
    if (this.editing || location.protocol !== "https:") return;
    this.editing = true;
    const seq = ++this.sequence;
    try {
      const request = { action };
      if (action === "pair_code" && !window.confirm(
        "Allow one more device on your own Home Assistant account to use your MG controls and location for 24 hours? Only enter the code on your own device."
      )) return;
      if (action === "unpair" && !window.confirm("Remove the paired device and cancel any pending code?")) return;
      if (action === "pair_device") {
        const code = window.prompt("Enter the 10-digit code shown on the device that connected MG for "+car.model+".");
        if (code == null) return;
        request.code = code.replace(/\s/g,"");
        if (!/^\d{10}$/.test(request.code)) return window.alert("Enter all 10 digits.");
      }
      if (seq !== this.sequence) return;
      const result = await this.post(request);
      if (seq !== this.sequence) return;
      if (action === "pair_code" && result.status === "pair_code" && /^\d{10}$/.test(result.code)) {
        window.alert("On your other device go to Account → Manage profiles → Enter pairing code.\n\n"+
          result.code.slice(0,5)+" "+result.code.slice(5)+"\n\nOne use within two minutes. Never share this code.");
      } else if (result.status !== "updated") {
        window.alert("Pairing failed. Check both devices use the same Home Assistant account and request a new code.");
      } else {
        this.details = null;
        this.dispatchEvent(new CustomEvent("garage-updated"));
      }
    } catch {
      window.alert("Could not check pairing. Refresh your garage.");
    } finally {
      if (seq === this.sequence) {
        this.editing = false;
        await this.refresh();
      }
    }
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
    if (car.owner && car.pairMode === "primary") {
      add(section,"p","Pair a second device on this Home Assistant login for 24 hours. For another driver, use vehicle sharing.");
      add(section,"button","Get pairing code").onclick=()=>this.pairDevice(car,"pair_code");
      if (car.paired) add(section,"button","Remove paired device").onclick=()=>this.pairDevice(car,"unpair");
    } else if (car.owner && car.pairMode === "enter") {
      add(section,"button","Enter pairing code").onclick=()=>this.pairDevice(car,"pair_device");
    } else if (car.pairMode === "paired") {
      add(section,"p","Paired device. Manage sharing on the device that connected MG.");
    }
    if (car.access) add(section,"p",car.access==="vehicle"?"Shared controls and vehicle reports. MG must also allow each request.":"Door access only.");
    if (typeof car.historyEnabled==="boolean")
      add(section,"p",car.historyEnabled?"Background history · "+car.historyStatus:"Background history is off in this profile’s integration options.");
    if (car.drivers) {
      add(section, "button", car.paused ? "Resume controls" : "Pause all controls").onclick =
        () => this.doorAction(car, null, car.paused ? "resume" : "pause");
    }
    if (car.drivers && !car.paused) {
      add(section, "p", "Share this vehicle with another driver");
      const scope=add(section,"select");
      scope.setAttribute("aria-label","Vehicle permissions");
      add(scope,"option","Doors only").value="doors";
      add(scope,"option","All supported controls, reports and location").value="vehicle";
      const minutes=add(section,"select");
      minutes.setAttribute("aria-label","Duration of new door grants");
      for (const n of [15,30,60,1440]) {
        const option=add(minutes,"option",n<60?n+" minutes":n===60?"1 hour":"24 hours");
        option.value=String(n);
        option.selected=n===60;
      }
      for (const driver of car.drivers) {
        if (driver.self) continue;
        const row = add(section, "div");
        add(row, "span", driver.name+(driver.allowed?(driver.scope==="vehicle"?" · Full vehicle access":" · Doors only"):""));
        add(row, "button", driver.allowed ? "Revoke access" : "Grant access").onclick =
          () => this.doorAction(car, driver, null, {minutes:Number(minutes.value),scope:scope.value});
      }
      if (!car.drivers.some(d=>!d.self)) add(section,"small","Add the other Home Assistant user as a viewer in the direct profile first.");
    }
    if (car.doors) {
      const row = add(section, "div");
      for (const door of ["lock", "unlock"]) {
        add(row, "button", door === "lock" ? "Lock doors" : "Unlock doors").onclick = () =>
          this.doorAction(car, null, door);
      }
    }
    if (!car.paused && Array.isArray(car.commands)) {
      const options = car.commands.filter(k=>Object.hasOwn(CARD_COMMANDS,k));
      const menu=add(section,"details");
      menu.open=this.openControls===car.target;
      menu.ontoggle=()=>{ if (menu.isConnected) this.openControls=menu.open?car.target:null; };
      add(menu,"summary","Vehicle controls");
      for (const command of options) {
        if (command.startsWith("read_")) {
          add(section,"button",CARD_COMMANDS[command]).onclick=()=>this.doorAction(car,null,command);
        } else if (!/^(ac_|target_|seat_|current_|schedule_charge$)/.test(command)) {
          add(menu,"button",CARD_COMMANDS[command]).onclick=()=>this.doorAction(car,null,command);
        }
      }
      for (const [prefix,title] of [["ac_","A/C"],["target_","Battery target"],["seat_left_","Left seat"],["seat_right_","Right seat"],["current_","AC current"]]) {
        const presets=options.filter(k=>k.startsWith(prefix));
        if (!presets.length) continue;
        const row=add(menu,"div");
        const setting=add(row,"select");
        setting.setAttribute("aria-label",title);
        for (const key of presets) add(setting,"option",(prefix==="current_"?"AC current · ":"")+CARD_COMMANDS[key]).value=key;
        add(row,"button","Review").onclick=()=>this.doorAction(car,null,setting.value);
      }
      if (options.includes("schedule_charge")) {
        add(menu,"p","Charging window on the car clock");
        const inputs=["Start","End"].map(k=>{
          const input=add(menu,"input");
          input.type="time";
          input.setAttribute("aria-label",k);
          return input;
        });
        add(menu,"button","Review schedule").onclick=()=>{
          const [start,end]=inputs.map(el=>el.value);
          if (!start || !end || start===end) return window.alert("Choose two different times.");
          this.doorAction(car,null,"schedule_charge",{start,end});
        };
      }
    }
    if (car.owner) {
      const error = {
        save_failed:"Connected for this session only. Home Assistant could not save your MG login.",
        remove_failed:"Could not remove the saved login. Check your Home Assistant storage before restarting.",
        restore_failed:"Home Assistant could not restore your MG login. Please reconnect.",
      }[car.loginError];
      if (error) add(section,"p",error);
      if (car.remembered || car.loginError === "remove_failed") {
        add(section,"p","MG login saved on this Home Assistant.");
        add(section,"button","Forget saved login").onclick=async()=>{
          if (!window.confirm("Remove the saved MG login? This leaves any active connection running until disconnect or restart.")) return;
          try {
            if ((await this.post({action:"forget"})).status!=="forgotten") throw Error();
            await this.refresh();
          } catch { window.alert("Could not confirm removal. Check the connection and storage."); }
        };
      }
      this.accountPanel(section, car, add);
      if (car.deviceManagement)
        add(section,"button","Signed-in Android devices").onclick=()=>this.devices(section,add);
    }
  }

  async devices(section,add) {
    if (this.editing) return;
    this.editing=true;
    const seq=++this.sequence;
    section.replaceChildren();
    const close=()=>{
      if (this.sequence!==seq) return;
      this.editing=false;
      this.refresh();
    };
    add(section,"button","Back to profile").onclick=close;
    add(section,"h3","Your Android sign-ins");
    try {
      const result=await this.post({action:"devices"});
      if (seq!==this.sequence) return;
      if (result.status!=="ok") throw Error();
      if (!result.devices.length) add(section,"p","No Android app sessions on this account.");
      for (const device of result.devices) {
        const label="Android · signed in "+new Date(device.created).toLocaleString("en-GB");
        add(section,"p",label+(device.current?" · This device":"")+(device.primary?" · MG connection":""));
        if (device.last) add(section,"small","Last token renewal "+new Date(device.last).toLocaleString("en-GB"));
        if (device.current) continue;
        const button=add(section,"button","Sign out device");
        button.onclick=async()=>{
          if (seq!==this.sequence || !window.confirm(label+"\nSign out this device? "+
            (device.primary?"This also disconnects MG and forgets its saved login. ":"")+
            "Local records and reminders are cleared when the app detects sign-out.")) return;
          button.disabled=true;
          try {
            const reply=await this.post({action:"sign_out_device",device:device.id,confirm:true});
            if (reply.status!=="signed_out") throw Error();
            window.alert("Device signed out. Offline devices update when they reconnect.");
          } catch { window.alert("Sign-out could not be confirmed. Reopen the device list to check."); }
          close();
        };
      }
    } catch { add(section,"p","Cannot list Android sign-ins. Check your connection and reopen this list."); }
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
            this.details = null;
            this.dispatchEvent(new CustomEvent("garage-updated"));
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
              remove_failed: "Could not remove saved login. Check Home Assistant storage.",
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
        if (!window.confirm("Disconnect MG for "+car.model+"? This forgets any saved MG login and stops background updates until you reconnect.")) return cancel();
        await submit({ action: "disconnect" });
        return;
      }
      message.textContent =
        "Home Assistant will sign you in to MG. This may sign you out of iSMART.";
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
      let remember;
      if (typeof car.remembered==="boolean") {
        const label=add(section,"label");
        remember=add(label,"input");
        remember.type="checkbox";
        remember.checked=false;
        add(label,"span","Remember MG login after restarts and updates");
        add(section,"small","Stores encrypted MG credentials and a separate key on Home Assistant. Anyone with the entire configuration or a decrypted backup can recover them. Disconnect to forget.");
      }
      add(section, "button", "Sign in to MG").onclick = () => {
        const data = {
          action: "connect",
          email: email.value.trim(),
          password: password.value,
          suffix: suffix?.value.trim() || "",
          remember: remember?.checked===true,
        };
        password.value = "";
        submit(data);
      };
      add(section, "button", "Cancel").onclick = cancel;
    };
  }

  async doorAction(car, driver, door, options={}) {
    if (this.editing || location.protocol !== "https:") return;
    this.editing = true;
    const sequence = ++this.sequence;
    const send = (action, extra) => this.post({ target: car.target, action, ...extra });
    try {
      let result;
      if (door === "pause" || door === "resume") {
        if (
          !window.confirm(
              "Clear shared permissions and " + door + " controls for " + car.model + "?"+
              (door==="pause" && car.remembered ? " This also forgets the saved MG login." : ""),
          )
        )
          return;
        result = await send(door, {});
      } else if (driver) {
        const question = driver.allowed
          ? "Revoke vehicle access for " + driver.name + " on " + car.model + "?"
          : options.scope==="vehicle"
          ? "Give "+driver.name+" access to "+car.model+" for "+options.minutes+" minutes? This includes unlocking, precise location, climate, windows, charging and schedules. Changes to schedules can outlast access. MG sharing is also required."
          : "Allow " +
            driver.name +
            " to physically lock and unlock " +
            car.model +
            " for "+options.minutes+" minutes? They also need their own MG permission.";
        if (!window.confirm(question)) return;
        result = await send(driver.allowed ? "revoke" : "grant", { driver: driver.key, ...(!driver.allowed && options) });
      } else {
        const prepared = await send("prepare", { door, ...options });
        if (sequence !== this.sequence) return;
        if (prepared.status !== "confirm" || !prepared.nonce) {
          window.alert("Door access unavailable. Refresh and check permissions.");
          return;
        }
        const word = CARD_COMMANDS[door] ? "SEND" : door.toUpperCase();
        const action = (door.startsWith("current_")?"Set AC current to ":"")+(CARD_COMMANDS[door] || door + " doors")+
          (door==="schedule_charge"?" "+options.start+"–"+options.end+" on the car clock":"");
        const instruction = door.startsWith("current_")
          ? "Check the cable and charger ratings before changing the current."
          : door.startsWith("read_")
          ? "This requests fresh status and may wake the car."
          : door === "close_windows"
            ? "Check the parked car and make sure all windows are clear."
            : "Check the parked vehicle is safe.";
        if (
          window.prompt(
            action + " on " + car.model + ". " + instruction +
            " Type " + word + " to confirm within 45 seconds."
          ) !== word || sequence !== this.sequence
        )
          return;
        result = await send("confirm", { door, nonce: prepared.nonce, ...options });
      }
      if (sequence !== this.sequence || result.status === "updated") return;
      if (result.status === "reported") {
        if (this.details?.target!==car.target) this.details={target:car.target};
        this.details[door]={...result,expires:Date.now()+300000};
        this.onVehicleReport?.(car,door,result);
        this.expireReports();
        return;
      }
      window.alert(
        {
          no_data: "MG did not return valid readings.",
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
        await this.refresh();
      }
    }
  }

  expireReports() {
    clearTimeout(this.expireTimer);
    if (!this.details) return;
    const times=[];
    for (const key of ["read_details","read_charge"]) {
      const report=this.details[key];
      if (!report) continue;
      if (report.expires<=Date.now()) delete this.details[key];
      else times.push(report.expires);
    }
    if (!times.length) this.details=null;
    else this.expireTimer=setTimeout(()=>{
      this.expireReports();
      this.shadowRoot?.querySelectorAll?.("[data-expiry]").forEach(node=>{
        if (Number(node.dataset.expiry)<=Date.now()) node.remove();
      });
      this.refresh();
    },Math.max(1, Math.min(...times)-Date.now()));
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
      select {max-width:80%;padding:9px;background:var(--card-background-color,#263442);color:inherit}
      details {padding:12px 0} summary {cursor:pointer}
      small {display:block; font-size:12px; font-weight:400}
      button {color:var(--primary-color); background:none; border:0; cursor:pointer; padding:10px}
      input {box-sizing:border-box; display:block; width:100%; color:inherit;
        font:inherit; padding:12px; margin:8px 0; background:transparent;
        border:1px solid var(--divider-color); border-radius:8px}
      label {display:flex;align-items:center;gap:10px;margin:12px 0}
      input[type=checkbox] {width:20px;height:20px;flex:none;accent-color:var(--primary-color)}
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
      const cached=car.target && car.target===this.details?.target && car.commands && !car.paused ? this.details : null;
      const report=key=>cached?.[key]?.expires>Date.now() && car.commands?.includes(key)?cached[key]:null;
      const details=report("read_details"), charging=report("read_charge");
      if (details) {
        const fix=details.location;
        const place=add(section,"p",fix ? "Location · "+fix.latitude+", "+fix.longitude+" · "+
          new Date(fix.updated).toLocaleString("en-GB") : "MG did not report a dated GPS fix.");
        place.setAttribute("data-expiry",String(details.expires));
      }
      const units={outside:" °C",voltage:" V",
        chargeTarget:"%",packCurrent:" A",packPower:" kW",packVoltage:" V",chargeMinutes:" min"};
      const extra = Object.fromEntries(Object.entries(car.readings || {}).filter(
        ([key])=>!details?.readings?.[key] && !charging?.readings?.[key]
      ));
      for (const data of [details,charging,{readings:extra}]) {
        if (!data) continue;
        for (const [key,item] of Object.entries(data.readings||{})) {
          if (["battery","range","cabin","charging","locked"].includes(key)) continue;
          const row=add(section,"div");
          if (data.expires) row.setAttribute("data-expiry",String(data.expires));
          const name=key.replace(/Km$/,"").replace(/[A-Z]/g,c=>" "+c.toLowerCase());
          add(row,"span",name[0].toUpperCase()+name.slice(1));
          const value=typeof item.value==="boolean" ?
            (/Door$|Window$|^(bonnet|boot|sunroof)$/.test(key)?(item.value?"Open":"Closed"):(item.value?"Yes":"No")) :
            Number.isFinite(item.value) && key.startsWith("tyre") ? Math.round(item.value*14.5038)+" psi" :
            Number.isFinite(item.value) && (key==="odometer" || key.endsWith("Km")) ? (item.value/1.609344).toFixed(1)+" mi" :
            item.value+(units[key]||"");
          const cell=add(row,"strong",value);
          add(cell,"small",(data.timeSource==="retrieved"?"Retrieved ":"")+new Date(item.updated).toLocaleString("en-GB"));
        }
      }
      for (const [key, label, suffix] of [
        ["battery", "Battery", "%"],
        ["range", "Range", " mi"],
        ["cabin", "Cabin", " °C"],
        ["charging", "Charging"],
        ["locked", "Doors"],
      ]) {
        const live=details?.readings?.[key], saved=car.readings?.[key];
        const item=live && !(Date.parse(saved?.updated)>Date.parse(live.updated))?live:saved;
        if (!item) {
          add(section, "p", label + " not reported");
          continue;
        }
        const row = add(section, "div");
        if (item===live) row.setAttribute("data-expiry",String(details.expires));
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
