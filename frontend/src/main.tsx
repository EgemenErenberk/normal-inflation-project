import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { initializeDemoApi } from './services'
import './index.css'

function render() {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}

if (import.meta.env.VITE_USE_MOCK_DATA === 'true') {
  void initializeDemoApi().then(render)
} else {
  render()
}
