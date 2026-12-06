import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';

mount(App, { target: document.getElementById('app')! });

// The app shell's service worker (ADR 0053), in a production build only: Vite's dev server never has one. After
// the page's own loads, so its precache of the build doesn't compete with them.
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch((err) => console.warn('loam: no service worker:', err)));
}
