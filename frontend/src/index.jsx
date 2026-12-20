import React from 'react';
import ReactDOM from 'react-dom/client';
import './index.css';
import App from './App';

// Photo Cleaner has no service worker: drop any left by another app on this address
// (see public/sw.js, which handles the case where that worker still serves its own page)
navigator.serviceWorker?.getRegistrations()
  .then((registrations) => registrations.forEach((registration) => registration.unregister()))
  .catch(() => {});

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
