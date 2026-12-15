import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { Gilmok } from './gilmok/Gilmok'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>{/^\/gilmok\/?$/.test(location.pathname) ? <Gilmok /> : <App />}</StrictMode>,
)
