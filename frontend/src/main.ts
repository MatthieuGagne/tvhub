import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';
import { retireServiceWorker } from './lib/retireServiceWorker';

mount(App, { target: document.getElementById('app')! });

window.addEventListener('load', () => {
  retireServiceWorker().catch((e) => console.warn('service worker cleanup failed', e));
});
