import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';
import { isNative } from './lib/platform';
import { setUpServiceWorker } from './lib/serviceWorker';

mount(App, { target: document.getElementById('app')! });

window.addEventListener('load', () => {
  setUpServiceWorker(isNative()).catch((e) => console.warn('service worker setup failed', e));
});
