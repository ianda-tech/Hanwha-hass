class HanwhaVisionPanel extends HTMLElement {
  set hass(hass) {
    this._hass = hass;
    if (!this._started) {
      this._started = true;
      this._load();
    }
  }

  async _load() {
    this._show("Loading cameras…");
    try {
      const session = await this._hass.callWS({ type: "hanwha_vision/proxy_session" });
      const secure = location.protocol === "https:" ? "; Secure" : "";
      document.cookie =
        "hanwha_vision_proxy=" +
        session.token +
        "; Path=/api/hanwha_vision/proxy; SameSite=Lax; Max-Age=" +
        session.max_age +
        secure;
      const cameras = await this._hass.callWS({ type: "hanwha_vision/cameras" });
      this._cameras(cameras);
    } catch (_err) {
      this._show("The camera list could not be loaded.");
    }
  }

  _cameras(cameras) {
    this.replaceChildren();
    const style = document.createElement("style");
    style.textContent =
      ":host{display:block;height:100%;background:var(--primary-background-color);color:var(--primary-text-color)}" +
      ".wrap{display:flex;height:100%}.list{width:240px;overflow:auto;padding:12px;border-right:1px solid var(--divider-color)}" +
      "button{display:block;width:100%;text-align:left;margin:0 0 8px;padding:8px;background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);cursor:pointer}" +
      "iframe{flex:1;border:0;width:100%;height:100%;background:var(--primary-background-color)}";
    const wrap = document.createElement("div");
    wrap.className = "wrap";
    const list = document.createElement("div");
    list.className = "list";
    const note = document.createElement("p");
    note.textContent =
      "Video plugins in a camera page do not play through this page. Settings pages do.";
    list.append(note);
    const frame = document.createElement("iframe");
    frame.title = "Camera page";
    if (!cameras.length) {
      const empty = document.createElement("p");
      empty.textContent = "No cameras are connected.";
      list.append(empty);
    }
    for (const camera of cameras) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = camera.label || camera.device_id;
      button.addEventListener("click", () => {
        frame.src = "/api/hanwha_vision/proxy/" + encodeURIComponent(camera.device_id) + "/";
      });
      list.append(button);
    }
    wrap.append(list, frame);
    this.append(style, wrap);
  }

  _show(text) {
    this.replaceChildren();
    const paragraph = document.createElement("p");
    paragraph.textContent = text;
    this.append(paragraph);
  }
}

if (!customElements.get("hanwha-vision-panel")) {
  customElements.define("hanwha-vision-panel", HanwhaVisionPanel);
}
