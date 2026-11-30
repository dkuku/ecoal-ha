import './style.css';
import { mount, unmount } from 'svelte';
import App from './App.svelte';

class EcoalPanel extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._app = null;
    this._hassCallback = null;
  }

  set hass(hass) {
    this._hass = hass;
    if (this._hassCallback) {
      this._hassCallback(hass);
    } else if (this.isConnected && !this._app) {
      this._mount();
    }
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    if (!this._app) {
      this._mount();
    }
  }

  disconnectedCallback() {
    if (this._app) {
      unmount(this._app);
      this._app = null;
      this._hassCallback = null;
    }
  }

  _mount() {
    const shadow = this.shadowRoot || this.attachShadow({ mode: 'open' });
    shadow.innerHTML = '';

    const link = document.createElement('link');
    link.rel = 'stylesheet';
    let version = '';
    try {
      version = new URL(import.meta.url).searchParams.get('v') || '';
    } catch (_) {}
    link.href = `/ecoal_ui/bundle.css${version ? `?v=${encodeURIComponent(version)}` : ''}`;
    shadow.appendChild(link);

    const container = document.createElement('div');
    container.id = 'app';
    container.style.display = 'flex';
    container.style.flexDirection = 'column';
    container.style.minHeight = '100%';
    shadow.appendChild(container);

    this._app = mount(App, {
      target: container,
      props: {
        hass: this._hass,
        onRegisterHassUpdater: (cb) => {
          this._hassCallback = cb;
          if (this._hass) cb(this._hass);
        },
      },
    });
  }
}

if (!customElements.get('ecoal-panel')) {
  customElements.define('ecoal-panel', EcoalPanel);
}

const standaloneTarget = document.getElementById('app');
let app = null;
if (standaloneTarget) {
  app = mount(App, {
    target: standaloneTarget,
  });
}

export default app;
