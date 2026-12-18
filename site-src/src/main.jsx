import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@shared/fonts.css';
import './styles.css';
import '@shared/futuristic.css';
import App from './App.jsx';

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>
);
